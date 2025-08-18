"""
Simple in-memory rate limiter for multi-repo operations.
"""

import time
import logging
from typing import Dict, List
from collections import defaultdict, deque
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

class RateLimiter:
    """Simple in-memory rate limiter with sliding window"""
    
    def __init__(self):
        # Store request timestamps per client
        self._requests: Dict[str, deque] = defaultdict(deque)
        self._last_cleanup = time.time()
    
    def is_allowed(self, client_id: str, max_requests: int = 5, window_seconds: int = 300) -> bool:
        """
        Check if a request is allowed for the given client.
        
        Args:
            client_id: Unique identifier for the client (e.g., IP + user agent hash)
            max_requests: Maximum number of requests allowed in the window
            window_seconds: Time window in seconds (default: 5 requests per 5 minutes)
        
        Returns:
            True if request is allowed, False otherwise
        """
        now = time.time()
        window_start = now - window_seconds
        
        # Clean up old requests for this client
        client_requests = self._requests[client_id]
        while client_requests and client_requests[0] < window_start:
            client_requests.popleft()
        
        # Check if under limit
        if len(client_requests) < max_requests:
            client_requests.append(now)
            self._periodic_cleanup(now)
            return True
        
        logger.warning(f"Rate limit exceeded for client {client_id[:8]}... ({len(client_requests)}/{max_requests})")
        return False
    
    def get_remaining(self, client_id: str, max_requests: int = 5, window_seconds: int = 300) -> int:
        """Get remaining requests for a client"""
        now = time.time()
        window_start = now - window_seconds
        
        client_requests = self._requests[client_id]
        # Count requests in current window
        current_requests = sum(1 for req_time in client_requests if req_time >= window_start)
        
        return max(0, max_requests - current_requests)
    
    def get_reset_time(self, client_id: str, window_seconds: int = 300) -> float:
        """Get timestamp when rate limit will reset for client"""
        client_requests = self._requests[client_id]
        
        if not client_requests:
            return time.time()
        
        # Reset time is when the oldest request expires
        return client_requests[0] + window_seconds
    
    def _periodic_cleanup(self, now: float):
        """Clean up old requests every 10 minutes"""
        if now - self._last_cleanup < 600:  # 10 minutes
            return
        
        self._last_cleanup = now
        cleanup_threshold = now - 3600  # Remove requests older than 1 hour
        
        clients_to_remove = []
        for client_id, requests in self._requests.items():
            # Remove old requests
            while requests and requests[0] < cleanup_threshold:
                requests.popleft()
            
            # Remove clients with no recent requests
            if not requests:
                clients_to_remove.append(client_id)
        
        for client_id in clients_to_remove:
            del self._requests[client_id]
        
        logger.debug(f"Rate limiter cleanup: removed {len(clients_to_remove)} inactive clients")

# Global rate limiter instance
rate_limiter = RateLimiter()

def check_multi_repo_rate_limit(client_id: str) -> bool:
    """
    Check rate limit for multi-repo operations.
    Allows 3 multi-repo requests per 10 minutes per client.
    """
    return rate_limiter.is_allowed(client_id, max_requests=3, window_seconds=600)

def get_multi_repo_rate_limit_info(client_id: str) -> Dict[str, any]:
    """Get rate limit information for multi-repo operations"""
    remaining = rate_limiter.get_remaining(client_id, max_requests=3, window_seconds=600)
    reset_time = rate_limiter.get_reset_time(client_id, window_seconds=600)
    
    return {
        "limit": 3,
        "remaining": remaining,
        "reset": int(reset_time),
        "window_seconds": 600
    }