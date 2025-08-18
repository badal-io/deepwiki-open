'use client';

import React, { useState, useEffect } from 'react';
import { FaPlus, FaTrash, FaExclamationTriangle, FaSpinner } from 'react-icons/fa';

interface MultiRepoInputProps {
  value: string;
  onChange: (value: string) => void;
  isMultiMode: boolean;
  onToggleMode: (isMulti: boolean) => void;
  maxRepos?: number;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
  isProcessing?: boolean;
  multiRepoEnabled?: boolean;
}

export default function MultiRepoInput({
  value,
  onChange,
  isMultiMode,
  onToggleMode,
  maxRepos = 10,
  placeholder = "Enter repository URLs (one per line or comma-separated)",
  className = "",
  disabled = false,
  isProcessing = false,
  multiRepoEnabled = true
}: MultiRepoInputProps) {
  const [repos, setRepos] = useState<string[]>([]);
  const [errors, setErrors] = useState<string[]>([]);

  // Parse input value when switching modes or on mount
  useEffect(() => {
    if (isMultiMode) {
      const parsed = parseRepos(value);
      setRepos(parsed);
      validateRepos(parsed);
    }
  }, [isMultiMode]);

  const parseRepos = (input: string): string[] => {
    if (!input.trim()) return [];
    
    // Split by newlines or commas
    const lines = input.split(/[\n,]+/)
      .map(line => line.trim())
      .filter(line => line.length > 0);
    
    // Remove duplicates
    return [...new Set(lines)];
  };

  const validateRepos = (repoList: string[]): void => {
    const newErrors: string[] = [];
    
    repoList.forEach((repo, index) => {
      // Basic URL validation
      if (!isValidUrl(repo) && !isLocalPath(repo)) {
        newErrors[index] = `Invalid URL or path: ${repo}`;
      }
      
      // Check for forbidden patterns
      if (isForbiddenUrl(repo)) {
        newErrors[index] = `Forbidden URL pattern: ${repo}`;
      }
    });
    
    setErrors(newErrors);
  };

  const isValidUrl = (url: string): boolean => {
    try {
      const parsed = new URL(url);
      return parsed.protocol === 'http:' || parsed.protocol === 'https:';
    } catch {
      return false;
    }
  };

  const isLocalPath = (path: string): boolean => {
    // Simple check for local paths
    return path.startsWith('/') || path.startsWith('~') || path.includes(':\\');
  };

  const isForbiddenUrl = (url: string): boolean => {
    const forbidden = [
      /^file:\/\//i,
      /^ftp:\/\//i,
      /localhost/i,
      /127\.0\.0\.1/,
      /192\.168\./,
      /10\./,
      /172\.(1[6-9]|2[0-9]|3[01])\./
    ];
    
    return forbidden.some(pattern => pattern.test(url));
  };

  const handleTextAreaChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const input = e.target.value;
    onChange(input);
    
    const parsed = parseRepos(input);
    setRepos(parsed);
    validateRepos(parsed);
  };

  const handleSingleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    onChange(e.target.value);
  };

  const toggleMode = () => {
    onToggleMode(!isMultiMode);
  };

  const repoCount = repos.length;
  const hasErrors = errors.some(e => e);
  const exceedsLimit = repoCount > maxRepos;

  if (!isMultiMode) {
    // Single repo mode
    return (
      <div className="relative">
        <input
          type="text"
          value={value}
          onChange={handleSingleInputChange}
          placeholder="https://github.com/owner/repo"
          disabled={disabled || isProcessing}
          className={`w-full px-4 py-3 pr-24 rounded-lg border focus:outline-none focus:ring-2 ${
            disabled || isProcessing ? 'bg-gray-100 text-gray-500 cursor-not-allowed' : ''
          } ${className}`}
        />
        {multiRepoEnabled && (
          <button
            type="button"
            onClick={toggleMode}
            disabled={disabled || isProcessing}
            className="absolute right-2 top-1/2 -translate-y-1/2 px-3 py-1 text-sm bg-blue-500 text-white rounded hover:bg-blue-600 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            title={multiRepoEnabled ? "Switch to multi-repository mode" : "Multi-repository mode is disabled"}
          >
            Multi
          </button>
        )}
      </div>
    );
  }

  // Multi repo mode
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium">Multiple Repositories</span>
          {isProcessing && (
            <FaSpinner className="w-3 h-3 animate-spin text-blue-500" />
          )}
          <span className={`text-xs px-2 py-1 rounded ${
            exceedsLimit ? 'bg-red-100 text-red-600' : 'bg-blue-100 text-blue-600'
          }`}>
            {repoCount}/{maxRepos}
          </span>
        </div>
        <button
          type="button"
          onClick={toggleMode}
          disabled={disabled || isProcessing}
          className="text-sm text-blue-500 hover:text-blue-600 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          Switch to single
        </button>
      </div>

      <div className="relative">
        <textarea
          value={value}
          onChange={handleTextAreaChange}
          placeholder={isProcessing ? "Processing repositories..." : placeholder}
          rows={5}
          disabled={disabled || isProcessing}
          className={`w-full px-4 py-3 rounded-lg border resize-none focus:outline-none focus:ring-2 ${
            hasErrors || exceedsLimit ? 'border-red-500 focus:ring-red-500' : ''
          } ${disabled || isProcessing ? 'bg-gray-100 text-gray-500 cursor-not-allowed' : ''} ${className}`}
        />
      </div>

      {/* Error messages */}
      {hasErrors && (
        <div className="space-y-1">
          {errors.map((error, index) => error && (
            <div key={index} className="flex items-center gap-2 text-sm text-red-600">
              <FaExclamationTriangle className="w-3 h-3" />
              <span>Line {index + 1}: {error}</span>
            </div>
          ))}
        </div>
      )}

      {exceedsLimit && (
        <div className="flex items-center gap-2 text-sm text-red-600">
          <FaExclamationTriangle className="w-3 h-3" />
          <span>Maximum {maxRepos} repositories allowed</span>
        </div>
      )}

      {/* Processing message */}
      {isProcessing && (
        <div className="flex items-center gap-2 text-sm text-blue-600">
          <FaSpinner className="w-3 h-3 animate-spin" />
          <span>Creating fusion workspace... This may take a few minutes.</span>
        </div>
      )}

      {/* Helper text */}
      {!isProcessing && (
        <p className="text-xs text-gray-500">
          Enter repository URLs one per line or comma-separated. 
          Supports GitHub, GitLab, Bitbucket, and local paths.
        </p>
      )}
    </div>
  );
}