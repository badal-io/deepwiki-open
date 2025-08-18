"""
Background scheduler for maintenance tasks.
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional

from api.multi_repo import workspace_builder

logger = logging.getLogger(__name__)

class BackgroundScheduler:
    """Simple background scheduler for periodic tasks"""
    
    def __init__(self):
        self.running = False
        self.tasks = {}
        self._cleanup_task: Optional[asyncio.Task] = None
    
    async def start(self):
        """Start the background scheduler"""
        if self.running:
            return
        
        self.running = True
        logger.info("Starting background scheduler")
        
        # Start workspace cleanup task (runs every hour)
        self._cleanup_task = asyncio.create_task(self._workspace_cleanup_loop())
        logger.info("Workspace cleanup task started")
    
    async def stop(self):
        """Stop the background scheduler"""
        if not self.running:
            return
        
        self.running = False
        logger.info("Stopping background scheduler")
        
        # Cancel cleanup task
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
        
        logger.info("Background scheduler stopped")
    
    async def _workspace_cleanup_loop(self):
        """Background loop for workspace cleanup"""
        cleanup_interval = 3600  # 1 hour in seconds
        
        while self.running:
            try:
                await asyncio.sleep(cleanup_interval)
                
                if not self.running:
                    break
                
                logger.debug("Running workspace cleanup")
                cleaned = await workspace_builder.cleanup_expired_workspaces()
                
                if cleaned:
                    logger.info(f"Cleaned up {len(cleaned)} expired workspaces: {', '.join(cleaned)}")
                else:
                    logger.debug("No workspaces needed cleanup")
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in workspace cleanup loop: {e}", exc_info=True)
                # Continue running despite errors
                await asyncio.sleep(60)  # Wait 1 minute before retrying

# Global scheduler instance
scheduler = BackgroundScheduler()

# Startup and shutdown functions for FastAPI
async def start_scheduler():
    """Start the background scheduler on app startup"""
    await scheduler.start()

async def stop_scheduler():
    """Stop the background scheduler on app shutdown"""
    await scheduler.stop()