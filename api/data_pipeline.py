import adalflow as adal
from adalflow.core.types import Document, List
from adalflow.components.data_process import TextSplitter, ToEmbeddings
import os
import subprocess
import json
import tiktoken
import logging
import base64
import re
import glob
from adalflow.utils import get_adalflow_default_root_path
from adalflow.core.db import LocalDB
from api.config import configs, DEFAULT_EXCLUDED_DIRS, DEFAULT_EXCLUDED_FILES
from api.ollama_patch import OllamaDocumentProcessor
from urllib.parse import urlparse, urlunparse, quote
import requests
from requests.exceptions import RequestException

from api.tools.embedder import get_embedder
from typing import Any, Dict, List as TList
from api.prompts import (
    build_repo_prefix,
    build_summarize_architecture_prompt,
    build_function_hierarchy_prompt,
    build_function_summaries_prompt,
    build_stakeholders_prompt,
    build_business_logic_prompt,
)
from api.config import get_model_config
from adalflow.core.types import ModelType
from adalflow.core.types import Document as AdalDocument  # alias to avoid confusion

# Configure logging
logger = logging.getLogger(__name__)

# Maximum token limit for OpenAI embedding models
MAX_EMBEDDING_TOKENS = 8192

def count_tokens(text: str, is_ollama_embedder: bool = None) -> int:
    """
    Count the number of tokens in a text string using tiktoken.

    Args:
        text (str): The text to count tokens for.
        is_ollama_embedder (bool, optional): Whether using Ollama embeddings.
                                           If None, will be determined from configuration.

    Returns:
        int: The number of tokens in the text.
    """
    try:
        # Determine if using Ollama embedder if not specified
        if is_ollama_embedder is None:
            from api.config import is_ollama_embedder as check_ollama
            is_ollama_embedder = check_ollama()

        if is_ollama_embedder:
            encoding = tiktoken.get_encoding("cl100k_base")
        else:
            encoding = tiktoken.encoding_for_model("text-embedding-3-small")

        return len(encoding.encode(text))
    except Exception as e:
        # Fallback to a simple approximation if tiktoken fails
        logger.warning(f"Error counting tokens with tiktoken: {e}")
        # Rough approximation: 4 characters per token
        return len(text) // 4

def download_repo(repo_url: str, local_path: str, type: str = "github", access_token: str = None) -> str:
    """
    Downloads a Git repository (GitHub, GitLab, or Bitbucket) to a specified local path.

    Args:
        repo_url (str): The URL of the Git repository to clone.
        local_path (str): The local directory where the repository will be cloned.
        access_token (str, optional): Access token for private repositories.

    Returns:
        str: The output message from the `git` command.
    """
    try:
        # Check if Git is installed
        logger.info(f"Preparing to clone repository to {local_path}")
        subprocess.run(
            ["git", "--version"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Check if repository already exists
        if os.path.exists(local_path) and os.listdir(local_path):
            # Directory exists and is not empty
            logger.warning(f"Repository already exists at {local_path}. Using existing repository.")
            return f"Using existing repository at {local_path}"

        # Ensure the local path exists
        os.makedirs(local_path, exist_ok=True)

        # Prepare the clone URL with access token if provided
        clone_url = repo_url
        if access_token:
            parsed = urlparse(repo_url)
            # Determine the repository type and format the URL accordingly
            if type == "github":
                # Format: https://{token}@{domain}/owner/repo.git
                # Works for both github.com and enterprise GitHub domains
                clone_url = urlunparse((parsed.scheme, f"{access_token}@{parsed.netloc}", parsed.path, '', '', ''))
            elif type == "gitlab":
                # Format: https://oauth2:{token}@gitlab.com/owner/repo.git
                clone_url = urlunparse((parsed.scheme, f"oauth2:{access_token}@{parsed.netloc}", parsed.path, '', '', ''))
            elif type == "bitbucket":
                # Format: https://x-token-auth:{token}@bitbucket.org/owner/repo.git
                clone_url = urlunparse((parsed.scheme, f"x-token-auth:{access_token}@{parsed.netloc}", parsed.path, '', '', ''))

            logger.info("Using access token for authentication")

        # Clone the repository
        logger.info(f"Cloning repository from {repo_url} to {local_path}")
        # We use repo_url in the log to avoid exposing the token in logs
        result = subprocess.run(
            ["git", "clone", clone_url, local_path],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        logger.info("Repository cloned successfully")
        return result.stdout.decode("utf-8")

    except subprocess.CalledProcessError as e:
        error_msg = e.stderr.decode('utf-8')
        # Sanitize error message to remove any tokens
        if access_token and access_token in error_msg:
            error_msg = error_msg.replace(access_token, "***TOKEN***")
        raise ValueError(f"Error during cloning: {error_msg}")
    except Exception as e:
        raise ValueError(f"An unexpected error occurred: {str(e)}")

# Alias for backward compatibility
download_github_repo = download_repo

def read_all_documents(path: str, is_ollama_embedder: bool = None, excluded_dirs: List[str] = None, excluded_files: List[str] = None,
                      included_dirs: List[str] = None, included_files: List[str] = None):
    """
    Recursively reads all documents in a directory and its subdirectories.

    Args:
        path (str): The root directory path.
        is_ollama_embedder (bool, optional): Whether using Ollama embeddings for token counting.
                                           If None, will be determined from configuration.
        excluded_dirs (List[str], optional): List of directories to exclude from processing.
            Overrides the default configuration if provided.
        excluded_files (List[str], optional): List of file patterns to exclude from processing.
            Overrides the default configuration if provided.
        included_dirs (List[str], optional): List of directories to include exclusively.
            When provided, only files in these directories will be processed.
        included_files (List[str], optional): List of file patterns to include exclusively.
            When provided, only files matching these patterns will be processed.

    Returns:
        list: A list of Document objects with metadata.
    """
    documents = []
    # File extensions to look for, prioritizing code files
    code_extensions = [".py", ".js", ".ts", ".java", ".cpp", ".c", ".h", ".hpp", ".go", ".rs",
                       ".jsx", ".tsx", ".html", ".css", ".php", ".swift", ".cs"]
    doc_extensions = [".md", ".txt", ".rst", ".json", ".yaml", ".yml"]

    # Determine filtering mode: inclusion or exclusion
    use_inclusion_mode = (included_dirs is not None and len(included_dirs) > 0) or (included_files is not None and len(included_files) > 0)

    if use_inclusion_mode:
        # Inclusion mode: only process specified directories and files
        final_included_dirs = set(included_dirs) if included_dirs else set()
        final_included_files = set(included_files) if included_files else set()

        logger.info(f"Using inclusion mode")
        logger.info(f"Included directories: {list(final_included_dirs)}")
        logger.info(f"Included files: {list(final_included_files)}")

        # Convert to lists for processing
        included_dirs = list(final_included_dirs)
        included_files = list(final_included_files)
        excluded_dirs = []
        excluded_files = []
    else:
        # Exclusion mode: use default exclusions plus any additional ones
        final_excluded_dirs = set(DEFAULT_EXCLUDED_DIRS)
        final_excluded_files = set(DEFAULT_EXCLUDED_FILES)

        # Add any additional excluded directories from config
        if "file_filters" in configs and "excluded_dirs" in configs["file_filters"]:
            final_excluded_dirs.update(configs["file_filters"]["excluded_dirs"])

        # Add any additional excluded files from config
        if "file_filters" in configs and "excluded_files" in configs["file_filters"]:
            final_excluded_files.update(configs["file_filters"]["excluded_files"])

        # Add any explicitly provided excluded directories and files
        if excluded_dirs is not None:
            final_excluded_dirs.update(excluded_dirs)

        if excluded_files is not None:
            final_excluded_files.update(excluded_files)

        # Convert back to lists for compatibility
        excluded_dirs = list(final_excluded_dirs)
        excluded_files = list(final_excluded_files)
        included_dirs = []
        included_files = []

        logger.info(f"Using exclusion mode")
        logger.info(f"Excluded directories: {excluded_dirs}")
        logger.info(f"Excluded files: {excluded_files}")

    logger.info(f"Reading documents from {path}")

    def should_process_file(file_path: str, use_inclusion: bool, included_dirs: List[str], included_files: List[str],
                           excluded_dirs: List[str], excluded_files: List[str]) -> bool:
        """
        Determine if a file should be processed based on inclusion/exclusion rules.

        Args:
            file_path (str): The file path to check
            use_inclusion (bool): Whether to use inclusion mode
            included_dirs (List[str]): List of directories to include
            included_files (List[str]): List of files to include
            excluded_dirs (List[str]): List of directories to exclude
            excluded_files (List[str]): List of files to exclude

        Returns:
            bool: True if the file should be processed, False otherwise
        """
        file_path_parts = os.path.normpath(file_path).split(os.sep)
        file_name = os.path.basename(file_path)

        if use_inclusion:
            # Inclusion mode: file must be in included directories or match included files
            is_included = False

            # Check if file is in an included directory
            if included_dirs:
                for included in included_dirs:
                    clean_included = included.strip("./").rstrip("/")
                    if clean_included in file_path_parts:
                        is_included = True
                        break

            # Check if file matches included file patterns
            if not is_included and included_files:
                for included_file in included_files:
                    if file_name == included_file or file_name.endswith(included_file):
                        is_included = True
                        break

            # If no inclusion rules are specified for a category, allow all files from that category
            if not included_dirs and not included_files:
                is_included = True
            elif not included_dirs and included_files:
                # Only file patterns specified, allow all directories
                pass  # is_included is already set based on file patterns
            elif included_dirs and not included_files:
                # Only directory patterns specified, allow all files in included directories
                pass  # is_included is already set based on directory patterns

            return is_included
        else:
            # Exclusion mode: file must not be in excluded directories or match excluded files
            is_excluded = False

            # Check if file is in an excluded directory
            for excluded in excluded_dirs:
                clean_excluded = excluded.strip("./").rstrip("/")
                if clean_excluded in file_path_parts:
                    is_excluded = True
                    break

            # Check if file matches excluded file patterns
            if not is_excluded:
                for excluded_file in excluded_files:
                    if file_name == excluded_file:
                        is_excluded = True
                        break

            return not is_excluded

    # Process code files first
    for ext in code_extensions:
        files = glob.glob(f"{path}/**/*{ext}", recursive=True)
        for file_path in files:
            # Check if file should be processed based on inclusion/exclusion rules
            if not should_process_file(file_path, use_inclusion_mode, included_dirs, included_files, excluded_dirs, excluded_files):
                continue

            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()
                    relative_path = os.path.relpath(file_path, path)

                    # Determine if this is an implementation file
                    is_implementation = (
                        not relative_path.startswith("test_")
                        and not relative_path.startswith("app_")
                        and "test" not in relative_path.lower()
                    )

                    # Check token count
                    token_count = count_tokens(content, is_ollama_embedder)
                    if token_count > MAX_EMBEDDING_TOKENS * 10:
                        logger.warning(f"Skipping large file {relative_path}: Token count ({token_count}) exceeds limit")
                        continue

                    doc = Document(
                        text=content,
                        meta_data={
                            "file_path": relative_path,
                            "type": ext[1:],
                            "is_code": True,
                            "is_implementation": is_implementation,
                            "title": relative_path,
                            "token_count": token_count,
                        },
                    )
                    documents.append(doc)
            except Exception as e:
                logger.error(f"Error reading {file_path}: {e}")

    # Then process documentation files
    for ext in doc_extensions:
        files = glob.glob(f"{path}/**/*{ext}", recursive=True)
        for file_path in files:
            # Check if file should be processed based on inclusion/exclusion rules
            if not should_process_file(file_path, use_inclusion_mode, included_dirs, included_files, excluded_dirs, excluded_files):
                continue

            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()
                    relative_path = os.path.relpath(file_path, path)

                    # Check token count
                    token_count = count_tokens(content, is_ollama_embedder)
                    if token_count > MAX_EMBEDDING_TOKENS:
                        logger.warning(f"Skipping large file {relative_path}: Token count ({token_count}) exceeds limit")
                        continue

                    doc = Document(
                        text=content,
                        meta_data={
                            "file_path": relative_path,
                            "type": ext[1:],
                            "is_code": False,
                            "is_implementation": False,
                            "title": relative_path,
                            "token_count": token_count,
                        },
                    )
                    documents.append(doc)
            except Exception as e:
                logger.error(f"Error reading {file_path}: {e}")

    logger.info(f"Found {len(documents)} documents")
    return documents

def prepare_data_pipeline(is_ollama_embedder: bool = None):
    """
    Creates and returns the data transformation pipeline.

    Args:
        is_ollama_embedder (bool, optional): Whether to use Ollama for embedding.
                                           If None, will be determined from configuration.

    Returns:
        adal.Sequential: The data transformation pipeline
    """
    from api.config import get_embedder_config, is_ollama_embedder as check_ollama

    # Determine if using Ollama embedder if not specified
    if is_ollama_embedder is None:
        is_ollama_embedder = check_ollama()

    splitter = TextSplitter(**configs["text_splitter"])
    embedder_config = get_embedder_config()

    embedder = get_embedder()

    if is_ollama_embedder:
        # Use Ollama document processor for single-document processing
        embedder_transformer = OllamaDocumentProcessor(embedder=embedder)
    else:
        # Use batch processing for other embedders
        batch_size = embedder_config.get("batch_size", 500)
        embedder_transformer = ToEmbeddings(
            embedder=embedder, batch_size=batch_size
        )

    data_transformer = adal.Sequential(
        splitter, embedder_transformer
    )  # sequential will chain together splitter and embedder
    return data_transformer

def transform_documents_and_save_to_db(
    documents: List[Document], db_path: str, is_ollama_embedder: bool = None
) -> LocalDB:
    """
    Transforms a list of documents and saves them to a local database.

    Args:
        documents (list): A list of `Document` objects.
        db_path (str): The path to the local database file.
        is_ollama_embedder (bool, optional): Whether to use Ollama for embedding.
                                           If None, will be determined from configuration.
    """
    # Get the data transformer
    data_transformer = prepare_data_pipeline(is_ollama_embedder)

    # Save the documents to a local database
    db = LocalDB()
    db.register_transformer(transformer=data_transformer, key="split_and_embed")
    db.load(documents)
    db.transform(key="split_and_embed")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    db.save_state(filepath=db_path)
    return db

def get_github_file_content(repo_url: str, file_path: str, access_token: str = None) -> str:
    """
    Retrieves the content of a file from a GitHub repository using the GitHub API.
    Supports both public GitHub (github.com) and GitHub Enterprise (custom domains).
    
    Args:
        repo_url (str): The URL of the GitHub repository 
                       (e.g., "https://github.com/username/repo" or "https://github.company.com/username/repo")
        file_path (str): The path to the file within the repository (e.g., "src/main.py")
        access_token (str, optional): GitHub personal access token for private repositories

    Returns:
        str: The content of the file as a string

    Raises:
        ValueError: If the file cannot be fetched or if the URL is not a valid GitHub URL
    """
    try:
        # Parse the repository URL to support both github.com and enterprise GitHub
        parsed_url = urlparse(repo_url)
        if not parsed_url.scheme or not parsed_url.netloc:
            raise ValueError("Not a valid GitHub repository URL")

        # Check if it's a GitHub-like URL structure
        path_parts = parsed_url.path.strip('/').split('/')
        if len(path_parts) < 2:
            raise ValueError("Invalid GitHub URL format - expected format: https://domain/owner/repo")

        owner = path_parts[-2]
        repo = path_parts[-1].replace(".git", "")

        # Determine the API base URL
        if parsed_url.netloc == "github.com":
            # Public GitHub
            api_base = "https://api.github.com"
        else:
            # GitHub Enterprise - API is typically at https://domain/api/v3/
            api_base = f"{parsed_url.scheme}://{parsed_url.netloc}/api/v3"
        
        # Use GitHub API to get file content
        # The API endpoint for getting file content is: /repos/{owner}/{repo}/contents/{path}
        api_url = f"{api_base}/repos/{owner}/{repo}/contents/{file_path}"

        # Fetch file content from GitHub API
        headers = {}
        if access_token:
            headers["Authorization"] = f"token {access_token}"
        logger.info(f"Fetching file content from GitHub API: {api_url}")
        try:
            response = requests.get(api_url, headers=headers)
            response.raise_for_status()
        except RequestException as e:
            raise ValueError(f"Error fetching file content: {e}")
        try:
            content_data = response.json()
        except json.JSONDecodeError:
            raise ValueError("Invalid response from GitHub API")

        # Check if we got an error response
        if "message" in content_data and "documentation_url" in content_data:
            raise ValueError(f"GitHub API error: {content_data['message']}")

        # GitHub API returns file content as base64 encoded string
        if "content" in content_data and "encoding" in content_data:
            if content_data["encoding"] == "base64":
                # The content might be split into lines, so join them first
                content_base64 = content_data["content"].replace("\n", "")
                content = base64.b64decode(content_base64).decode("utf-8")
                return content
            else:
                raise ValueError(f"Unexpected encoding: {content_data['encoding']}")
        else:
            raise ValueError("File content not found in GitHub API response")

    except Exception as e:
        raise ValueError(f"Failed to get file content: {str(e)}")

def get_gitlab_file_content(repo_url: str, file_path: str, access_token: str = None) -> str:
    """
    Retrieves the content of a file from a GitLab repository (cloud or self-hosted).

    Args:
        repo_url (str): The GitLab repo URL (e.g., "https://gitlab.com/username/repo" or "http://localhost/group/project")
        file_path (str): File path within the repository (e.g., "src/main.py")
        access_token (str, optional): GitLab personal access token

    Returns:
        str: File content

    Raises:
        ValueError: If anything fails
    """
    try:
        # Parse and validate the URL
        parsed_url = urlparse(repo_url)
        if not parsed_url.scheme or not parsed_url.netloc:
            raise ValueError("Not a valid GitLab repository URL")

        gitlab_domain = f"{parsed_url.scheme}://{parsed_url.netloc}"
        if parsed_url.port not in (None, 80, 443):
            gitlab_domain += f":{parsed_url.port}"
        path_parts = parsed_url.path.strip("/").split("/")
        if len(path_parts) < 2:
            raise ValueError("Invalid GitLab URL format — expected something like https://gitlab.domain.com/group/project")

        # Build project path and encode for API
        project_path = "/".join(path_parts).replace(".git", "")
        encoded_project_path = quote(project_path, safe='')

        # Encode file path
        encoded_file_path = quote(file_path, safe='')

        # Try to get the default branch from the project info
        default_branch = None
        try:
            project_info_url = f"{gitlab_domain}/api/v4/projects/{encoded_project_path}"
            project_headers = {}
            if access_token:
                project_headers["PRIVATE-TOKEN"] = access_token
            
            project_response = requests.get(project_info_url, headers=project_headers)
            if project_response.status_code == 200:
                project_data = project_response.json()
                default_branch = project_data.get('default_branch', 'main')
                logger.info(f"Found default branch: {default_branch}")
            else:
                logger.warning(f"Could not fetch project info, using 'main' as default branch")
                default_branch = 'main'
        except Exception as e:
            logger.warning(f"Error fetching project info: {e}, using 'main' as default branch")
            default_branch = 'main'

        api_url = f"{gitlab_domain}/api/v4/projects/{encoded_project_path}/repository/files/{encoded_file_path}/raw?ref={default_branch}"
        # Fetch file content from GitLab API
        headers = {}
        if access_token:
            headers["PRIVATE-TOKEN"] = access_token
        logger.info(f"Fetching file content from GitLab API: {api_url}")
        try:
            response = requests.get(api_url, headers=headers)
            response.raise_for_status()
            content = response.text
        except RequestException as e:
            raise ValueError(f"Error fetching file content: {e}")

        # Check for GitLab error response (JSON instead of raw file)
        if content.startswith("{") and '"message":' in content:
            try:
                error_data = json.loads(content)
                if "message" in error_data:
                    raise ValueError(f"GitLab API error: {error_data['message']}")
            except json.JSONDecodeError:
                pass

        return content

    except Exception as e:
        raise ValueError(f"Failed to get file content: {str(e)}")

def get_bitbucket_file_content(repo_url: str, file_path: str, access_token: str = None) -> str:
    """
    Retrieves the content of a file from a Bitbucket repository using the Bitbucket API.

    Args:
        repo_url (str): The URL of the Bitbucket repository (e.g., "https://bitbucket.org/username/repo")
        file_path (str): The path to the file within the repository (e.g., "src/main.py")
        access_token (str, optional): Bitbucket personal access token for private repositories

    Returns:
        str: The content of the file as a string
    """
    try:
        # Extract owner and repo name from Bitbucket URL
        if not (repo_url.startswith("https://bitbucket.org/") or repo_url.startswith("http://bitbucket.org/")):
            raise ValueError("Not a valid Bitbucket repository URL")

        parts = repo_url.rstrip('/').split('/')
        if len(parts) < 5:
            raise ValueError("Invalid Bitbucket URL format")

        owner = parts[-2]
        repo = parts[-1].replace(".git", "")

        # Try to get the default branch from the repository info
        default_branch = None
        try:
            repo_info_url = f"https://api.bitbucket.org/2.0/repositories/{owner}/{repo}"
            repo_headers = {}
            if access_token:
                repo_headers["Authorization"] = f"Bearer {access_token}"
            
            repo_response = requests.get(repo_info_url, headers=repo_headers)
            if repo_response.status_code == 200:
                repo_data = repo_response.json()
                default_branch = repo_data.get('mainbranch', {}).get('name', 'main')
                logger.info(f"Found default branch: {default_branch}")
            else:
                logger.warning(f"Could not fetch repository info, using 'main' as default branch")
                default_branch = 'main'
        except Exception as e:
            logger.warning(f"Error fetching repository info: {e}, using 'main' as default branch")
            default_branch = 'main'

        # Use Bitbucket API to get file content
        # The API endpoint for getting file content is: /2.0/repositories/{owner}/{repo}/src/{branch}/{path}
        api_url = f"https://api.bitbucket.org/2.0/repositories/{owner}/{repo}/src/{default_branch}/{file_path}"

        # Fetch file content from Bitbucket API
        headers = {}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        logger.info(f"Fetching file content from Bitbucket API: {api_url}")
        try:
            response = requests.get(api_url, headers=headers)
            if response.status_code == 200:
                content = response.text
            elif response.status_code == 404:
                raise ValueError("File not found on Bitbucket. Please check the file path and repository.")
            elif response.status_code == 401:
                raise ValueError("Unauthorized access to Bitbucket. Please check your access token.")
            elif response.status_code == 403:
                raise ValueError("Forbidden access to Bitbucket. You might not have permission to access this file.")
            elif response.status_code == 500:
                raise ValueError("Internal server error on Bitbucket. Please try again later.")
            else:
                response.raise_for_status()
                content = response.text
            return content
        except RequestException as e:
            raise ValueError(f"Error fetching file content: {e}")

    except Exception as e:
        raise ValueError(f"Failed to get file content: {str(e)}")


def get_file_content(repo_url: str, file_path: str, type: str = "github", access_token: str = None) -> str:
    """
    Retrieves the content of a file from a Git repository (GitHub or GitLab).

    Args:
        repo_url (str): The URL of the repository
        file_path (str): The path to the file within the repository
        access_token (str, optional): Access token for private repositories

    Returns:
        str: The content of the file as a string

    Raises:
        ValueError: If the file cannot be fetched or if the URL is not valid
    """
    if type == "github":
        return get_github_file_content(repo_url, file_path, access_token)
    elif type == "gitlab":
        return get_gitlab_file_content(repo_url, file_path, access_token)
    elif type == "bitbucket":
        return get_bitbucket_file_content(repo_url, file_path, access_token)
    else:
        raise ValueError("Unsupported repository URL. Only GitHub and GitLab are supported.")

class DatabaseManager:
    """
    Manages the creation, loading, transformation, and persistence of LocalDB instances.
    """

    def __init__(self):
        self.db = None
        self.repo_url_or_path = None
        self.repo_paths = None

    def prepare_database(self, repo_url_or_path: str, type: str = "github", access_token: str = None, is_ollama_embedder: bool = None,
                       excluded_dirs: List[str] = None, excluded_files: List[str] = None,
                       included_dirs: List[str] = None, included_files: List[str] = None) -> List[Document]:
        """
        Create a new database from the repository.

        Args:
            repo_url_or_path (str): The URL or local path of the repository
            access_token (str, optional): Access token for private repositories
            is_ollama_embedder (bool, optional): Whether to use Ollama for embedding.
                                               If None, will be determined from configuration.
            excluded_dirs (List[str], optional): List of directories to exclude from processing
            excluded_files (List[str], optional): List of file patterns to exclude from processing
            included_dirs (List[str], optional): List of directories to include exclusively
            included_files (List[str], optional): List of file patterns to include exclusively

        Returns:
            List[Document]: List of Document objects
        """
        self.reset_database()
        self._create_repo(repo_url_or_path, type, access_token)
        return self.prepare_db_index(is_ollama_embedder=is_ollama_embedder, excluded_dirs=excluded_dirs, excluded_files=excluded_files,
                                   included_dirs=included_dirs, included_files=included_files)

    def reset_database(self):
        """
        Reset the database to its initial state.
        """
        self.db = None
        self.repo_url_or_path = None
        self.repo_paths = None

    def _extract_repo_name_from_url(self, repo_url_or_path: str, repo_type: str) -> str:
        # Extract owner and repo name to create unique identifier
        url_parts = repo_url_or_path.rstrip('/').split('/')

        if repo_type in ["github", "gitlab", "bitbucket"] and len(url_parts) >= 5:
            # GitHub URL format: https://github.com/owner/repo
            # GitLab URL format: https://gitlab.com/owner/repo or https://gitlab.com/group/subgroup/repo
            # Bitbucket URL format: https://bitbucket.org/owner/repo
            owner = url_parts[-2]
            repo = url_parts[-1].replace(".git", "")
            repo_name = f"{owner}_{repo}"
        else:
            repo_name = url_parts[-1].replace(".git", "")
        return repo_name

    def _create_repo(self, repo_url_or_path: str, repo_type: str = "github", access_token: str = None) -> None:
        """
        Download and prepare all paths.
        Paths:
        ~/.adalflow/repos/{owner}_{repo_name} (for url, local path will be the same)
        ~/.adalflow/databases/{owner}_{repo_name}.pkl

        Args:
            repo_url_or_path (str): The URL or local path of the repository
            access_token (str, optional): Access token for private repositories
        """
        logger.info(f"Preparing repo storage for {repo_url_or_path}...")

        try:
            root_path = get_adalflow_default_root_path()

            os.makedirs(root_path, exist_ok=True)
            # url
            if repo_url_or_path.startswith("https://") or repo_url_or_path.startswith("http://"):
                # Extract the repository name from the URL
                repo_name = self._extract_repo_name_from_url(repo_url_or_path, repo_type)
                logger.info(f"Extracted repo name: {repo_name}")

                save_repo_dir = os.path.join(root_path, "repos", repo_name)

                # Check if the repository directory already exists and is not empty
                if not (os.path.exists(save_repo_dir) and os.listdir(save_repo_dir)):
                    # Only download if the repository doesn't exist or is empty
                    download_repo(repo_url_or_path, save_repo_dir, repo_type, access_token)
                else:
                    logger.info(f"Repository already exists at {save_repo_dir}. Using existing repository.")
            else:  # local path
                repo_name = os.path.basename(repo_url_or_path)
                save_repo_dir = repo_url_or_path

            save_db_file = os.path.join(root_path, "databases", f"{repo_name}.pkl")
            os.makedirs(save_repo_dir, exist_ok=True)
            os.makedirs(os.path.dirname(save_db_file), exist_ok=True)

            self.repo_paths = {
                "save_repo_dir": save_repo_dir,
                "save_db_file": save_db_file,
            }
            self.repo_url_or_path = repo_url_or_path
            logger.info(f"Repo paths: {self.repo_paths}")

        except Exception as e:
            logger.error(f"Failed to create repository structure: {e}")
            raise

    def prepare_db_index(self, is_ollama_embedder: bool = None, excluded_dirs: List[str] = None, excluded_files: List[str] = None,
                        included_dirs: List[str] = None, included_files: List[str] = None) -> List[Document]:
        """
        Prepare the indexed database for the repository.

        Args:
            is_ollama_embedder (bool, optional): Whether to use Ollama for embedding.
                                               If None, will be determined from configuration.
            excluded_dirs (List[str], optional): List of directories to exclude from processing
            excluded_files (List[str], optional): List of file patterns to exclude from processing
            included_dirs (List[str], optional): List of directories to include exclusively
            included_files (List[str], optional): List of file patterns to include exclusively

        Returns:
            List[Document]: List of Document objects
        """
        # check the database
        if self.repo_paths and os.path.exists(self.repo_paths["save_db_file"]):
            logger.info("Loading existing database...")
            try:
                self.db = LocalDB.load_state(self.repo_paths["save_db_file"])
                documents = self.db.get_transformed_data(key="split_and_embed")
                if documents:
                    logger.info(f"Loaded {len(documents)} documents from existing database")
                    return documents
            except Exception as e:
                logger.error(f"Error loading existing database: {e}")
                # Continue to create a new database

        # prepare the database
        logger.info("Creating new database...")
        documents = read_all_documents(
            self.repo_paths["save_repo_dir"],
            is_ollama_embedder=is_ollama_embedder,
            excluded_dirs=excluded_dirs,
            excluded_files=excluded_files,
            included_dirs=included_dirs,
            included_files=included_files
        )
        self.db = transform_documents_and_save_to_db(
            documents, self.repo_paths["save_db_file"], is_ollama_embedder=is_ollama_embedder
        )
        logger.info(f"Total documents: {len(documents)}")
        transformed_docs = self.db.get_transformed_data(key="split_and_embed")
        logger.info(f"Total transformed documents: {len(transformed_docs)}")
        return transformed_docs

    def prepare_retriever(self, repo_url_or_path: str, type: str = "github", access_token: str = None):
        """
        Prepare the retriever for a repository.
        This is a compatibility method for the isolated API.

        Args:
            repo_url_or_path (str): The URL or local path of the repository
            access_token (str, optional): Access token for private repositories

        Returns:
            List[Document]: List of Document objects
        """
        return self.prepare_database(repo_url_or_path, type, access_token)


# --- Cross-repo interaction scaffolding ---
def detect_cross_repo_interactions(per_repo: TList[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Build an integration map by scanning each repo's code for:
    - HTTP client calls (fetch, axios, requests)
    - HTTP server routes (FastAPI/Starlette, Express)
    - Event producers/consumers (Kafka, Redis, AMQP) — heuristic only
    - Shared model names (simple name overlaps across repos)

    Returns a dict with keys: nodes, edges, shared_models, events
    """
    nodes: TList[Dict[str, Any]] = []
    edges: TList[Dict[str, Any]] = []
    events: TList[Dict[str, Any]] = []
    shared_models: TList[Dict[str, Any]] = []

    # Helper: repo node id and local scan path
    root_path = get_adalflow_default_root_path()
    repo_to_scanpath: Dict[str, str] = {}
    repo_to_models: Dict[str, set] = {}
    servers: Dict[str, TList[Dict[str, Any]]] = {}  # repo -> list of {method, path, file, line}
    clients: Dict[str, TList[Dict[str, Any]]] = {}  # repo -> list of {method, url, file, line}

    def node_id_for(rtype: str, owner: str, repo: str) -> str:
        return f"{rtype}:{owner}/{repo}".strip(':')

    # Build nodes and determine scan paths
    for p in per_repo:
        owner = p.get('owner') or ''
        repo = p.get('repo') or ''
        repo_type = (p.get('repo_type') or '').lower()
        nid = node_id_for(repo_type, owner, repo)
        nodes.append({'id': nid, 'owner': owner, 'repo': repo, 'type': repo_type or 'service'})
        # Known layout from DatabaseManager: ~/.adalflow/repos/{owner}_{repo}
        scan_path = os.path.join(root_path, 'repos', f"{owner}_{repo}")
        if os.path.isdir(scan_path):
            repo_to_scanpath[nid] = scan_path
        else:
            # If not found, skip scanning this repo
            continue

    # Regex patterns
    import re as _re
    fetch_re = _re.compile(r"fetch\s*\(\s*(['\"])([^'\"]+)\1", _re.IGNORECASE)
    axios_call_re = _re.compile(r"axios(?:\.(get|post|put|delete|patch))?\s*\(\s*([^\)]+)\)", _re.IGNORECASE)
    requests_re = _re.compile(r"requests\.(get|post|put|delete|patch)\s*\(\s*(['\"])([^'\"]+)\2", _re.IGNORECASE)
    # Server routes
    fastapi_deco_re = _re.compile(r"@(?:app|router)\.(get|post|put|delete|patch)\(\s*(['\"])([^'\"]+)\2", _re.IGNORECASE)
    express_route_re = _re.compile(r"app\.(get|post|put|delete|patch)\(\s*(['\"])([^'\"]+)\2", _re.IGNORECASE)
    # Events (simple)
    kafka_topic_re = _re.compile(r"send\s*\(\s*(['\"])([^'\"]+)\1")
    redis_pub_re = _re.compile(r"publish\s*\(\s*(['\"])([^'\"]+)\1", _re.IGNORECASE)
    amqp_pub_re = _re.compile(r"channel\.publish\s*\(\s*(['\"])([^'\"]+)\1", _re.IGNORECASE)
    # Model names
    class_re = _re.compile(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)")
    interface_re = _re.compile(r"\binterface\s+([A-Za-z_][A-Za-z0-9_]*)")
    type_re = _re.compile(r"\btype\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*")

    code_exts = ('.ts', '.tsx', '.js', '.jsx', '.py')

    def _rel(path: str, base: str) -> str:
        try:
            return os.path.relpath(path, base)
        except Exception:
            return path

    # Scan repos
    for nid, base in repo_to_scanpath.items():
        clients[nid] = []
        servers[nid] = []
        repo_to_models[nid] = set()
        for fp in glob.glob(f"{base}/**/*", recursive=True):
            if not fp.endswith(code_exts):
                continue
            try:
                with open(fp, 'r', encoding='utf-8', errors='ignore') as f:
                    lines = f.readlines()
            except Exception:
                continue
            for lineno, line in enumerate(lines, start=1):
                # Clients
                m = fetch_re.search(line)
                if m:
                    url = m.group(2).strip()
                    clients[nid].append({'method': 'GET', 'url': url, 'file': _rel(fp, base), 'line': lineno, 'evidence': line.strip()})
                m = axios_call_re.search(line)
                if m:
                    meth = (m.group(1) or '').upper() or 'GET'
                    arg = m.group(2)
                    # try to pull first string literal as url
                    um = _re.search(r"(['\"])([^'\"]+)\1", arg)
                    url = um.group(2) if um else arg.strip()
                    clients[nid].append({'method': meth, 'url': url, 'file': _rel(fp, base), 'line': lineno, 'evidence': line.strip()})
                m = requests_re.search(line)
                if m:
                    meth = (m.group(1) or '').upper()
                    url = m.group(3).strip()
                    clients[nid].append({'method': meth, 'url': url, 'file': _rel(fp, base), 'line': lineno, 'evidence': line.strip()})

                # Servers
                m = fastapi_deco_re.search(line)
                if m:
                    meth = (m.group(1) or '').upper()
                    path = m.group(3)
                    servers[nid].append({'method': meth, 'path': path, 'file': _rel(fp, base), 'line': lineno, 'evidence': line.strip()})
                m = express_route_re.search(line)
                if m:
                    meth = (m.group(1) or '').upper()
                    path = m.group(3)
                    servers[nid].append({'method': meth, 'path': path, 'file': _rel(fp, base), 'line': lineno, 'evidence': line.strip()})

                # Events (producer/consumer unknown; mark generic)
                for rx, etype in ((kafka_topic_re, 'kafka'), (redis_pub_re, 'redis'), (amqp_pub_re, 'amqp')):
                    mm = rx.search(line)
                    if mm:
                        topic = mm.group(2)
                        events.append({'repo': nid, 'system': etype, 'topic': topic, 'file': _rel(fp, base), 'line': lineno})

                # Models
                for rx in (class_re, interface_re, type_re):
                    mm = rx.search(line)
                    if mm:
                        repo_to_models[nid].add(mm.group(1))

        # Next.js API routes (derive from file path)
        for route_file in glob.glob(f"{base}/src/app/api/**/route.ts", recursive=True):
            rel = _rel(route_file, base)
            # derive path after src/app
            try:
                idx = rel.index("src/app/")
                sub = rel[idx + len("src/app/"):]
                # remove /route.ts
                if sub.endswith('/route.ts'):
                    sub = sub[:-len('/route.ts')]
                path = '/' + sub
                servers[nid].append({'method': 'GET', 'path': path, 'file': rel, 'line': 1, 'evidence': 'Next.js route'})
            except Exception:
                pass

    # Match clients to servers by path suffix (ignore host), case-sensitive path
    def _extract_path(url: str) -> str:
        if not url:
            return ''
        if url.startswith('http://') or url.startswith('https://'):
            try:
                from urllib.parse import urlparse
                return urlparse(url).path or '/'
            except Exception:
                return url
        return url

    for src_repo, cl in clients.items():
        for c in cl:
            cpath = _extract_path(c['url'])
            for dst_repo, sv in servers.items():
                for s in sv:
                    if not cpath or not s.get('path'):
                        continue
                    if cpath == s['path'] or cpath.endswith(s['path']) or s['path'].endswith(cpath):
                        edges.append({
                            'type': 'http',
                            'from': src_repo,
                            'to': dst_repo,
                            'method': c.get('method') or s.get('method'),
                            'endpoint': s['path'],
                            'client_evidence': {'file': c['file'], 'line': c['line'], 'code': c['evidence']},
                            'server_evidence': {'file': s['file'], 'line': s['line'], 'code': s['evidence']},
                        })

    # Shared models by simple name overlap
    nid_list = list(repo_to_models.keys())
    for i in range(len(nid_list)):
        for j in range(i + 1, len(nid_list)):
            a, b = nid_list[i], nid_list[j]
            inter = sorted(list(repo_to_models[a].intersection(repo_to_models[b])))
            if inter:
                shared_models.append({'between': [a, b], 'models': inter})

    return { 'nodes': nodes, 'edges': edges, 'events': events, 'shared_models': shared_models }


def generate_interactions_mermaid(integration_map: Dict[str, Any]) -> str:
    """
    Produce Mermaid diagrams: a simple graph and a lightweight sequence for top edges.
    """
    nodes = integration_map.get('nodes', [])
    edges = integration_map.get('edges', [])
    lines: TList[str] = ["graph TD"]
    # Declare nodes
    for n in nodes:
        node_id = n.get('id', '').replace(':', '_').replace('/', '_')
        label = n.get('id', node_id)
        lines.append(f"  {node_id}[{label}]")
    # Draw edges if any
    for e in edges:
        src = (e.get('from', '') or '').replace(':', '_').replace('/', '_')
        dst = (e.get('to', '') or '').replace(':', '_').replace('/', '_')
        label = (e.get('method') or '') + ' ' + (e.get('endpoint') or e.get('event') or e.get('type') or '')
        if src and dst:
            if label:
                lines.append(f"  {src}-->{dst}:::edgeText")
            else:
                lines.append(f"  {src}-->{dst}")
    # Add a sequence diagram for up to 5 edges
    if edges:
        lines.append("")
        lines.append("sequenceDiagram")
        seen_pairs = set()
        for e in edges[:5]:
            src = e.get('from', '')
            dst = e.get('to', '')
            key = (src, dst)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            method = e.get('method') or ''
            endpoint = e.get('endpoint') or e.get('event') or ''
            lines.append(f"  participant {src.replace(':','_').replace('/','_')} as {src}")
            lines.append(f"  participant {dst.replace(':','_').replace('/','_')} as {dst}")
            lines.append(f"  {src.replace(':','_').replace('/','_')}->>{dst.replace(':','_').replace('/','_')}: {method} {endpoint}")
    return "\n".join(lines)


def generate_architecture_system_md(system_id: str, per_repo: TList[Dict[str, Any]], integration_map: Dict[str, Any]) -> str:
    """
    Compose a top-level markdown summary linking repositories and integration points.
    """
    lines: TList[str] = []
    lines.append(f"# System Architecture ({len(per_repo)} repos)")
    lines.append("")
    lines.append("## Repositories")
    for p in per_repo:
        repo_type = p.get('repo_type') or 'repo'
        owner = p.get('owner') or ''
        repo = p.get('repo') or ''
        lines.append(f"- {repo_type}:{owner}/{repo}")
    lines.append("")
    lines.append("## Integration Points")
    if integration_map.get('edges'):
        for e in integration_map['edges']:
            etype = e.get('type', 'link')
            src = e.get('from', '')
            dst = e.get('to', '')
            endpoint = e.get('endpoint') or e.get('event') or ''
            if endpoint:
                lines.append(f"- {src} → {dst}: {etype} {endpoint}")
            else:
                lines.append(f"- {src} → {dst}: {etype}")
    else:
        lines.append("- (No cross-repo edges detected)")
    lines.append("")
    lines.append(
        "> Diagram preview available in interactions.mmd. This file is generated and may be enhanced with richer detection later."
    )
    return "\n".join(lines)


# --- Per-repo artifact generation ---
def _csv_to_list(value: Any) -> TList[str]:
    try:
        if value is None:
            return []
        if isinstance(value, list):
            # already a list
            return [str(v).strip() for v in value if str(v).strip()]
        # split by comma
        return [s.strip() for s in str(value).split(',') if s.strip()]
    except Exception:
        return []


def _build_files_excerpt(documents: TList[Document], max_files: int = 30, max_chars_per_file: int = 1500) -> str:
    lines: TList[str] = []
    if not documents:
        return "(no files indexed)"
    for i, doc in enumerate(documents[:max_files]):
        try:
            path = doc.meta_data.get("file_path") if hasattr(doc, "meta_data") else None
            header = f"=== {path or 'unknown'} ==="
            body = (doc.text or "")[:max_chars_per_file]
            lines.append(header)
            lines.append(body)
            lines.append("")
        except Exception:
            continue
    return "\n".join(lines)


def _ensure_repo_id_format(raw_id: Any, repo_prefix: str) -> str:
    try:
        text = str(raw_id or "").strip()
        if not text:
            return f"{repo_prefix}::README.md#root"
        # Remove accidental whitespace
        text = text.replace(" ", "")
        # Ensure prefix
        if not text.startswith(f"{repo_prefix}::"):
            # If text already contains '::', take the part after it
            if "::" in text:
                _, rest = text.split("::", 1)
                text = f"{repo_prefix}::{rest}"
            else:
                text = f"{repo_prefix}::{text}"
        # Ensure file#symbol anchor exists
        after = text.split("::", 1)[1]
        if "#" not in after or after.endswith("#"):
            # Default anchor
            if after:
                if after.endswith("#"):
                    after = after + "root"
            else:
                after = "README.md#root"
            text = f"{repo_prefix}::{after}"
        return text
    except Exception:
        return f"{repo_prefix}::README.md#root"


def _normalize_hierarchy_nodes(nodes: TList[Dict[str, Any]], repo_prefix: str) -> None:
    if not isinstance(nodes, list):
        return
    for n in nodes:
        try:
            if isinstance(n, dict):
                n["id"] = _ensure_repo_id_format(n.get("id"), repo_prefix)
                if "children" in n:
                    _normalize_hierarchy_nodes(n.get("children") or [], repo_prefix)
        except Exception:
            continue


def generate_per_repo_artifacts(repo, req):
    """
    Generate per-repository artifacts and persist them under the deterministic system directory.

    Args:
        repo: RepoInfo-like object (expects owner, repo, type, token, localPath, repoUrl)
        req: MultiRepoAnalyzeRequest-like object (expects repos, language, provider, model, include/exclude filters)

    Returns:
        PerRepoArtifacts model instance from api.api
    """
    # Local imports to avoid circular dependencies at module import time
    from api.api import compute_system_id, get_system_dir, write_text, PerRepoArtifacts

    owner = (getattr(repo, 'owner', '') or '').strip() or 'unknown'
    repo_name = (getattr(repo, 'repo', '') or '').strip() or 'unknown'
    repo_type = (getattr(repo, 'type', 'github') or 'github').strip()

    language = getattr(req, 'language', 'en') or 'en'
    system_id = compute_system_id(getattr(req, 'repos', []) or [], language)
    sys_dir = get_system_dir(system_id)

    # Resolve repository URL or local path
    if repo_type == 'local' and getattr(repo, 'localPath', None):
        repo_url_or_path = getattr(repo, 'localPath')
    elif getattr(repo, 'repoUrl', None):
        repo_url_or_path = getattr(repo, 'repoUrl')
    else:
        if repo_type == 'gitlab':
            repo_url_or_path = f"https://gitlab.com/{owner}/{repo_name}"
        elif repo_type == 'bitbucket':
            repo_url_or_path = f"https://bitbucket.org/{owner}/{repo_name}"
        else:
            # default to GitHub
            repo_url_or_path = f"https://github.com/{owner}/{repo_name}"

    # Prepare/include/exclude filters
    excluded_dirs = _csv_to_list(getattr(req, 'excluded_dirs', None)) or None
    excluded_files = _csv_to_list(getattr(req, 'excluded_files', None)) or None
    included_dirs = _csv_to_list(getattr(req, 'included_dirs', None)) or None
    included_files = _csv_to_list(getattr(req, 'included_files', None)) or None

    # Build index and obtain documents
    documents: TList[Document] = []
    try:
        dbm = DatabaseManager()
        documents = dbm.prepare_database(
            repo_url_or_path=repo_url_or_path,
            type=repo_type,
            access_token=getattr(repo, 'token', None),
            excluded_dirs=excluded_dirs,
            excluded_files=excluded_files,
            included_dirs=included_dirs,
            included_files=included_files,
        )
        # Prefer transformed docs if available
        try:
            if dbm.db:
                transformed = dbm.db.get_transformed_data(key='split_and_embed')
                if transformed:
                    documents = transformed
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Failed to prepare database/index for {repo_type}:{owner}/{repo_name}: {e}")
        # Continue with empty documents
        documents = []

    # Build repo prefix and lightweight excerpts for prompts
    repo_prefix = build_repo_prefix(repo_type, owner, repo_name)
    files_excerpt = _build_files_excerpt(documents)

    # Paths
    base = f"{owner}_{repo_name}"
    arch_md = os.path.join(sys_dir, f"architecture_{base}.md")
    arch_mmd = os.path.join(sys_dir, f"architecture_{base}.mmd")
    func_h = os.path.join(sys_dir, f"function_hierarchy_{base}.json")
    func_s = os.path.join(sys_dir, f"function_summaries_{base}.json")
    stake = os.path.join(sys_dir, f"stakeholders_{base}.json")
    biz = os.path.join(sys_dir, f"business-logic_{base}.json")

    # Prepare prompts
    arch_prompt = build_summarize_architecture_prompt(repo_prefix, files_excerpt, language)
    func_h_prompt = build_function_hierarchy_prompt(repo_prefix, files_excerpt, language)
    func_s_prompt = build_function_summaries_prompt(repo_prefix, files_excerpt, language)
    stake_prompt = build_stakeholders_prompt(repo_prefix, files_excerpt, language)
    biz_prompt = build_business_logic_prompt(repo_prefix, files_excerpt, language)

    def _call_llm(prompt: str) -> str:
        try:
            provider = getattr(req, 'provider', None) or 'google'
            model = getattr(req, 'model', None)
            cfg = get_model_config(provider, model)
            model_client_cls = cfg["model_client"]
            model_kwargs = dict(cfg.get("model_kwargs", {}))
            # Prefer non-streaming for deterministic text
            if 'stream' in model_kwargs:
                model_kwargs['stream'] = False
            # Instantiate client and call
            client = model_client_cls()
            api_kwargs = client.convert_inputs_to_api_kwargs(
                input=prompt,
                model_kwargs=model_kwargs,
                model_type=ModelType.LLM,
            )
            completion = client.call(api_kwargs=api_kwargs, model_type=ModelType.LLM)
            # Normalize to string across client types
            try:
                # OpenAI/Azure: ChatCompletion
                if hasattr(completion, 'choices'):
                    choice0 = completion.choices[0]
                    if hasattr(choice0, 'message') and hasattr(choice0.message, 'content'):
                        return choice0.message.content or ""
                # Dashscope parse returns GeneratorOutput
                if hasattr(completion, 'data') and isinstance(getattr(completion, 'data'), (str,)):
                    return completion.data  # type: ignore
                # Fallback to string
                return str(completion)
            except Exception:
                return str(completion)
        except Exception as e:
            logger.warning(f"LLM call failed, falling back to deterministic scaffold: {e}")
            return ""

    # Call LLMs with graceful fallbacks
    arch_md_content = _call_llm(arch_prompt)
    if not arch_md_content or "# Architecture" not in arch_md_content:
        # Localized headings fallback
        headings_by_lang: Dict[str, Dict[str, str]] = {
            "en": {
                "title": "Architecture",
                "overview": "Overview",
                "key_modules": "Key Modules",
                "data_flows": "Data Flows",
                "infra": "Infra/Config",
                "risks": "Risks/Gaps",
                "cross": "Cross-Repo Relationships",
            },
            "es": {
                "title": "Arquitectura",
                "overview": "Resumen",
                "key_modules": "Módulos Clave",
                "data_flows": "Flujos de Datos",
                "infra": "Infra/Config",
                "risks": "Riesgos/Brechas",
                "cross": "Relaciones Entre Repos",
            },
            "fr": {
                "title": "Architecture",
                "overview": "Aperçu",
                "key_modules": "Modules Clés",
                "data_flows": "Flux de Données",
                "infra": "Infra/Config",
                "risks": "Risques/Lacunes",
                "cross": "Relations Inter-Repos",
            },
        }
        lang = (language or "en").lower()
        h = headings_by_lang.get(lang, headings_by_lang["en"])
        arch_md_content = (
            f"# {h['title']} — {repo_prefix}\n\n"
            f"## {h['overview']}\n\nDocuments indexed: {len(documents)}\n\n"
            f"## {h['key_modules']}\n\n- ...\n\n"
            f"## {h['data_flows']}\n\n- ...\n\n"
            f"## {h['infra']}\n\n- ...\n\n"
            f"## {h['risks']}\n\n- ...\n\n"
            f"## {h['cross']}\n\n- (to be enriched)\n"
        )

    arch_mmd_content = f"graph TD\n  A[{repo_prefix}]-->B[Key Modules]\n  A-->C[Data Flows]\n"

    def _safe_json_parse(text: str) -> Dict[str, Any]:
        try:
            return json.loads(text) if text else {}
        except Exception:
            # Try to salvage JSON-like content
            try:
                start = text.find('{')
                end = text.rfind('}')
                if start != -1 and end != -1 and end > start:
                    return json.loads(text[start:end+1])
            except Exception:
                pass
            return {}

    # Function hierarchy
    func_h_text = _call_llm(func_h_prompt)
    func_h_json = _safe_json_parse(func_h_text)
    if not func_h_json:
        func_h_json = {
            "repo": repo_prefix,
            "nodes": [
                {"id": f"{repo_prefix}::README.md#root", "type": "module", "children": []}
            ],
        }
    # Enforce exact ID format recursively
    _normalize_hierarchy_nodes(func_h_json.get("nodes", []), repo_prefix)

    # Function summaries
    func_s_text = _call_llm(func_s_prompt)
    func_s_json = _safe_json_parse(func_s_text)
    if not func_s_json:
        func_s_json = {
            "repo": repo_prefix,
            "functions": {
                f"{repo_prefix}::README.md#root": {
                    "summary": "Root module placeholder",
                    "params": [],
                    "returns": "",
                    "usages": []
                }
            }
        }
    try:
        funcs = func_s_json.setdefault("functions", {})
        fixed_funcs: Dict[str, Any] = {}
        for fid, fval in funcs.items():
            key = _ensure_repo_id_format(fid, repo_prefix)
            fixed_funcs[key] = fval
        func_s_json["functions"] = fixed_funcs
    except Exception:
        pass

    # Stakeholders
    stake_text = _call_llm(stake_prompt)
    stake_json = _safe_json_parse(stake_text)
    if not stake_json:
        stake_json = {"repo": repo_prefix, "stakeholders": []}

    # Business logic
    biz_text = _call_llm(biz_prompt)
    biz_json = _safe_json_parse(biz_text)
    if not biz_json:
        biz_json = {"repo": repo_prefix, "rules": []}

    # Ensure required section exists in architecture markdown
    if "Cross-Repo Relationships" not in arch_md_content:
        arch_md_content = arch_md_content.rstrip() + "\n\n## Cross-Repo Relationships\n\n- (to be enriched)\n"

    # Persist
    write_text(arch_md, arch_md_content)
    write_text(arch_mmd, arch_mmd_content)
    write_text(func_h, json.dumps(func_h_json, indent=2))
    write_text(func_s, json.dumps(func_s_json, indent=2))
    write_text(stake, json.dumps(stake_json, indent=2))
    write_text(biz, json.dumps(biz_json, indent=2))

    return PerRepoArtifacts(
        owner=owner,
        repo=repo_name,
        repo_type=repo_type,
        architecture_md_path=arch_md,
        architecture_mmd_path=arch_mmd,
        function_hierarchy_json_path=func_h,
        function_summaries_json_path=func_s,
        stakeholders_json_path=stake,
        business_logic_json_path=biz,
    )
