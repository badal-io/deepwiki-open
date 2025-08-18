'use client';

import React, { useState, useEffect } from 'react';
import { FaTrash, FaFolder, FaClock, FaDatabase, FaExternalLinkAlt, FaRefresh, FaSpinner, FaHeartbeat, FaCheckCircle, FaExclamationTriangle, FaTimes } from 'react-icons/fa';

interface Workspace {
  workspace_id: string;
  created_at: string;
  expires_at: string;
  size_mb: number;
  repo_count: number;
  repos: string[];
}

interface WorkspaceHealth {
  workspace_id: string;
  status: 'healthy' | 'warning' | 'failed' | 'unknown';
  errors: string[];
  warnings: string[];
  metrics?: {
    total_files: number;
    total_size_mb: number;
    repository_count: number;
  };
}

interface WorkspaceManagerProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function WorkspaceManager({ isOpen, onClose }: WorkspaceManagerProps) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deletingIds, setDeletingIds] = useState<Set<string>>(new Set());
  const [healthData, setHealthData] = useState<Map<string, WorkspaceHealth>>(new Map());
  const [checkingHealth, setCheckingHealth] = useState<Set<string>>(new Set());

  const fetchWorkspaces = async () => {
    try {
      setLoading(true);
      setError(null);
      
      const response = await fetch('/api/multi-repo/workspaces');
      if (!response.ok) {
        throw new Error(`Failed to fetch workspaces: ${response.status}`);
      }
      
      const data = await response.json();
      setWorkspaces(data.workspaces || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fetch workspaces');
    } finally {
      setLoading(false);
    }
  };

  const deleteWorkspace = async (workspaceId: string) => {
    if (!confirm('Are you sure you want to delete this workspace? This action cannot be undone.')) {
      return;
    }

    try {
      setDeletingIds(prev => new Set(prev).add(workspaceId));
      
      const response = await fetch(`/api/multi-repo/workspace/${workspaceId}`, {
        method: 'DELETE'
      });
      
      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.detail || `Failed to delete workspace: ${response.status}`);
      }
      
      // Remove from list
      setWorkspaces(prev => prev.filter(w => w.workspace_id !== workspaceId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to delete workspace');
    } finally {
      setDeletingIds(prev => {
        const newSet = new Set(prev);
        newSet.delete(workspaceId);
        return newSet;
      });
    }
  };

  const openWorkspace = (workspaceId: string) => {
    // Navigate to the workspace wiki
    window.open(`/${workspaceId}/multi-repo`, '_blank');
  };

  const checkWorkspaceHealth = async (workspaceId: string) => {
    try {
      setCheckingHealth(prev => new Set(prev).add(workspaceId));
      
      const response = await fetch(`/api/multi-repo/workspace/${workspaceId}/health`);
      
      if (response.ok) {
        const healthReport = await response.json();
        setHealthData(prev => new Map(prev).set(workspaceId, {
          workspace_id: workspaceId,
          status: healthReport.status,
          errors: healthReport.errors || [],
          warnings: healthReport.warnings || [],
          metrics: healthReport.metrics
        }));
      } else {
        setHealthData(prev => new Map(prev).set(workspaceId, {
          workspace_id: workspaceId,
          status: 'unknown',
          errors: [`Health check failed: ${response.status}`],
          warnings: []
        }));
      }
    } catch (err) {
      setHealthData(prev => new Map(prev).set(workspaceId, {
        workspace_id: workspaceId,
        status: 'unknown',
        errors: [err instanceof Error ? err.message : 'Health check failed'],
        warnings: []
      }));
    } finally {
      setCheckingHealth(prev => {
        const newSet = new Set(prev);
        newSet.delete(workspaceId);
        return newSet;
      });
    }
  };

  const getHealthIcon = (status: string) => {
    switch (status) {
      case 'healthy':
        return <FaCheckCircle className="w-4 h-4 text-green-500" />;
      case 'warning':
        return <FaExclamationTriangle className="w-4 h-4 text-yellow-500" />;
      case 'failed':
        return <FaTimes className="w-4 h-4 text-red-500" />;
      default:
        return <FaHeartbeat className="w-4 h-4 text-gray-400" />;
    }
  };

  const formatDate = (dateString: string) => {
    return new Date(dateString).toLocaleString();
  };

  const formatTimeRemaining = (expiresAt: string) => {
    const now = new Date();
    const expiry = new Date(expiresAt);
    const diff = expiry.getTime() - now.getTime();
    
    if (diff <= 0) {
      return 'Expired';
    }
    
    const hours = Math.floor(diff / (1000 * 60 * 60));
    const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
    
    if (hours > 24) {
      const days = Math.floor(hours / 24);
      return `${days}d ${hours % 24}h remaining`;
    } else if (hours > 0) {
      return `${hours}h ${minutes}m remaining`;
    } else {
      return `${minutes}m remaining`;
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchWorkspaces();
    }
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
      <div className="bg-white dark:bg-gray-800 rounded-lg shadow-xl max-w-4xl w-full mx-4 max-h-[80vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between p-6 border-b border-gray-200 dark:border-gray-600">
          <h2 className="text-xl font-semibold text-gray-900 dark:text-white">
            Multi-Repository Workspaces
          </h2>
          <div className="flex items-center gap-2">
            <button
              onClick={fetchWorkspaces}
              disabled={loading}
              className="p-2 text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-300 disabled:opacity-50"
              title="Refresh workspaces"
            >
              <FaRefresh className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              onClick={onClose}
              className="p-2 text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-300"
            >
              ×
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6">
          {error && (
            <div className="mb-4 p-4 bg-red-50 border border-red-200 rounded-md">
              <div className="text-red-800 text-sm">{error}</div>
            </div>
          )}

          {loading && workspaces.length === 0 ? (
            <div className="flex items-center justify-center py-12">
              <FaSpinner className="w-6 h-6 animate-spin text-gray-500" />
              <span className="ml-2 text-gray-600 dark:text-gray-400">Loading workspaces...</span>
            </div>
          ) : workspaces.length === 0 ? (
            <div className="text-center py-12">
              <FaFolder className="w-12 h-12 text-gray-400 mx-auto mb-4" />
              <h3 className="text-lg font-medium text-gray-900 dark:text-white mb-2">
                No workspaces found
              </h3>
              <p className="text-gray-600 dark:text-gray-400">
                Create a multi-repository workspace to see it here.
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {workspaces.map(workspace => (
                <div
                  key={workspace.workspace_id}
                  className="border border-gray-200 dark:border-gray-600 rounded-lg p-4 bg-gray-50 dark:bg-gray-700"
                >
                  <div className="flex items-start justify-between">
                    <div className="flex-1">
                      <div className="flex items-center gap-2 mb-2">
                        <FaFolder className="w-4 h-4 text-blue-500" />
                        <span className="font-medium text-gray-900 dark:text-white">
                          {workspace.workspace_id}
                        </span>
                        <div className="flex items-center gap-1">
                          <button
                            onClick={() => openWorkspace(workspace.workspace_id)}
                            className="p-1 text-gray-500 hover:text-blue-500 transition-colors"
                            title="Open workspace wiki"
                          >
                            <FaExternalLinkAlt className="w-3 h-3" />
                          </button>
                          <button
                            onClick={() => checkWorkspaceHealth(workspace.workspace_id)}
                            disabled={checkingHealth.has(workspace.workspace_id)}
                            className="p-1 text-gray-500 hover:text-green-500 transition-colors disabled:opacity-50"
                            title="Check workspace health"
                          >
                            {checkingHealth.has(workspace.workspace_id) ? (
                              <FaSpinner className="w-3 h-3 animate-spin" />
                            ) : (
                              getHealthIcon(healthData.get(workspace.workspace_id)?.status || 'unknown')
                            )}
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm text-gray-600 dark:text-gray-400">
                        <div className="flex items-center gap-2">
                          <FaClock className="w-3 h-3" />
                          <span>Created: {formatDate(workspace.created_at)}</span>
                        </div>
                        <div className="flex items-center gap-2">
                          <FaClock className="w-3 h-3" />
                          <span className={formatTimeRemaining(workspace.expires_at) === 'Expired' ? 'text-red-500' : ''}>
                            {formatTimeRemaining(workspace.expires_at)}
                          </span>
                        </div>
                        <div className="flex items-center gap-2">
                          <FaDatabase className="w-3 h-3" />
                          <span>{workspace.size_mb.toFixed(1)} MB</span>
                        </div>
                      </div>

                      <div className="mt-3">
                        <h4 className="text-sm font-medium text-gray-900 dark:text-white mb-1">
                          Repositories ({workspace.repo_count}):
                        </h4>
                        <div className="flex flex-wrap gap-1">
                          {workspace.repos.slice(0, 3).map((repo, index) => (
                            <span
                              key={index}
                              className="inline-block px-2 py-1 bg-blue-100 dark:bg-blue-900 text-blue-800 dark:text-blue-200 text-xs rounded"
                            >
                              {repo.split('/').slice(-2).join('/')}
                            </span>
                          ))}
                          {workspace.repos.length > 3 && (
                            <span className="inline-block px-2 py-1 bg-gray-100 dark:bg-gray-600 text-gray-600 dark:text-gray-300 text-xs rounded">
                              +{workspace.repos.length - 3} more
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Health Status Details */}
                      {healthData.has(workspace.workspace_id) && (
                        <div className="mt-3 p-3 bg-gray-100 dark:bg-gray-600 rounded-md">
                          <div className="flex items-center gap-2 mb-2">
                            {getHealthIcon(healthData.get(workspace.workspace_id)?.status || 'unknown')}
                            <span className="text-sm font-medium">
                              Health Status: {healthData.get(workspace.workspace_id)?.status || 'unknown'}
                            </span>
                          </div>
                          
                          {healthData.get(workspace.workspace_id)?.errors.length > 0 && (
                            <div className="mb-2">
                              <h5 className="text-xs font-medium text-red-600 dark:text-red-400 mb-1">Errors:</h5>
                              <ul className="text-xs text-red-600 dark:text-red-400 list-disc list-inside">
                                {healthData.get(workspace.workspace_id)?.errors.slice(0, 3).map((error, index) => (
                                  <li key={index}>{error}</li>
                                ))}
                              </ul>
                            </div>
                          )}
                          
                          {healthData.get(workspace.workspace_id)?.warnings.length > 0 && (
                            <div className="mb-2">
                              <h5 className="text-xs font-medium text-yellow-600 dark:text-yellow-400 mb-1">Warnings:</h5>
                              <ul className="text-xs text-yellow-600 dark:text-yellow-400 list-disc list-inside">
                                {healthData.get(workspace.workspace_id)?.warnings.slice(0, 3).map((warning, index) => (
                                  <li key={index}>{warning}</li>
                                ))}
                              </ul>
                            </div>
                          )}
                          
                          {healthData.get(workspace.workspace_id)?.metrics && (
                            <div className="grid grid-cols-3 gap-2 text-xs text-gray-600 dark:text-gray-400">
                              <span>Files: {healthData.get(workspace.workspace_id)?.metrics?.total_files || 0}</span>
                              <span>Size: {healthData.get(workspace.workspace_id)?.metrics?.total_size_mb || 0} MB</span>
                              <span>Repos: {healthData.get(workspace.workspace_id)?.metrics?.repository_count || 0}</span>
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="ml-4">
                      <button
                        onClick={() => deleteWorkspace(workspace.workspace_id)}
                        disabled={deletingIds.has(workspace.workspace_id)}
                        className="p-2 text-red-500 hover:text-red-700 disabled:opacity-50 disabled:cursor-not-allowed"
                        title="Delete workspace"
                      >
                        {deletingIds.has(workspace.workspace_id) ? (
                          <FaSpinner className="w-4 h-4 animate-spin" />
                        ) : (
                          <FaTrash className="w-4 h-4" />
                        )}
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="border-t border-gray-200 dark:border-gray-600 p-4">
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Workspaces are automatically cleaned up after 24 hours. 
            Generated wikis remain accessible until expiration.
          </p>
        </div>
      </div>
    </div>
  );
}