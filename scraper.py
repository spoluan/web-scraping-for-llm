#!/usr/bin/env python3
"""
Web Scraper for LLM RAG Context
================================
Scrapes documentation websites and converts them to markdown for LLM consumption.

Author: Sevendi Eldrige Rifki Poluan
Year: May 2026
"""

import re
import time
import json
import logging
import subprocess
from pathlib import Path
from urllib.parse import urljoin, urlparse
from datetime import datetime
from typing import Set, List, Dict, Optional
from dataclasses import dataclass, field

import yaml
import requests
from bs4 import BeautifulSoup
from markdownify import markdownify as md

# History file for tracking scraped URLs across runs
HISTORY_FILE = "scraped_history.json"
LOGS_DIR = "logs"


@dataclass
class ScrapedPage:
    """Represents a scraped page."""
    url: str
    title: str
    content: str
    depth: int
    scraped_at: datetime = field(default_factory=datetime.now)


class WebScraper:
    """Web scraper that converts documentation to markdown."""
    
    def __init__(self, config_path: str = "config.yaml"):
        self.config = self._load_config(config_path)
        self.run_timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        self._setup_logging()
        self.session = self._create_session()
        self.visited_urls: Set[str] = set()
        self.scraped_pages: List[ScrapedPage] = []  # Keep minimal metadata only
        self.base_domain: str = ""
        self.base_path: str = ""  # Base URL path to restrict crawling
        self._output_dir: Optional[Path] = None
        self._page_count: int = 0
        self._history: Dict[str, dict] = {}  # URL -> metadata
        self._history_file: Optional[Path] = None
        self._skipped_count: int = 0
        self._last_progress_time: float = 0
        self._discovered_urls: int = 0
        
    def _load_config(self, config_path: str) -> dict:
        """Load configuration from YAML file."""
        with open(config_path, 'r') as f:
            return yaml.safe_load(f)
    
    def _setup_logging(self) -> None:
        """Configure logging based on config with timestamped log files."""
        log_config = self.config.get('logging', {})
        level = getattr(logging, log_config.get('level', 'INFO'))
        
        # Create logs directory
        logs_dir = Path(LOGS_DIR)
        logs_dir.mkdir(parents=True, exist_ok=True)
        
        # Create timestamped log file for this run
        log_filename = f"scraper_{self.run_timestamp}.log"
        log_file_path = logs_dir / log_filename
        
        handlers = [logging.StreamHandler()]
        handlers.append(logging.FileHandler(log_file_path))
        
        logging.basicConfig(
            level=level,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=handlers,
            force=True  # Reset any existing logging config
        )
        self.logger = logging.getLogger(__name__)
        self.logger.info(f"Log file: {log_file_path}")
    
    def _create_session(self) -> requests.Session:
        """Create a requests session with configured headers."""
        session = requests.Session()
        session.headers.update(self.config.get('headers', {}))
        return session
    
    def _normalize_url(self, url: str) -> str:
        """Normalize URL by removing fragments and trailing slashes."""
        parsed = urlparse(url)
        # Remove fragment and normalize
        normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        return normalized.rstrip('/')
    
    def _load_history(self) -> None:
        """Load scraped URL history from file."""
        if not self._history_file:
            return
        
        if self._history_file.exists():
            try:
                with open(self._history_file, 'r', encoding='utf-8') as f:
                    self._history = json.load(f)
                self.logger.info(f"Loaded history: {len(self._history)} previously scraped URLs")
            except (json.JSONDecodeError, IOError) as e:
                self.logger.warning(f"Could not load history file: {e}")
                self._history = {}
        else:
            self._history = {}
    
    def _save_history(self) -> None:
        """Save scraped URL history to file."""
        if not self._history_file:
            return
        
        try:
            with open(self._history_file, 'w', encoding='utf-8') as f:
                json.dump(self._history, f, indent=2, default=str)
        except IOError as e:
            self.logger.error(f"Could not save history file: {e}")
    
    def _add_to_history(self, url: str, title: str) -> None:
        """Add a URL to the history after successful scrape."""
        normalized = self._normalize_url(url)
        self._history[normalized] = {
            'title': title,
            'scraped_at': datetime.now().isoformat(),
            'run': self.run_timestamp
        }
        # Save immediately to persist progress
        self._save_history()
    
    def _is_in_history(self, url: str) -> bool:
        """Check if URL was previously scraped."""
        normalized = self._normalize_url(url)
        return normalized in self._history
    
    def _is_valid_url(self, url: str) -> bool:
        """Check if URL should be scraped based on config rules."""
        scraping_config = self.config.get('scraping', {})
        
        # Check if already visited in this run
        normalized = self._normalize_url(url)
        if normalized in self.visited_urls:
            return False
        
        # Check if already scraped in previous runs (skip if in history)
        skip_scraped = scraping_config.get('skip_already_scraped', True)
        if skip_scraped and self._is_in_history(url):
            self._skipped_count += 1
            if self._skipped_count <= 10 or self._skipped_count % 100 == 0:
                self.logger.debug(f"Skipping already scraped: {url}")
            return False
        
        parsed = urlparse(url)
        
        # Check same domain restriction
        if scraping_config.get('same_domain_only', True):
            if parsed.netloc != self.base_domain:
                return False
        
        # Check base path restriction (only crawl URLs under the main URL)
        if scraping_config.get('restrict_to_base_path', True):
            if not parsed.path.startswith(self.base_path):
                self.logger.debug(f"Skipping URL outside base path: {url}")
                return False
        
        # Check language restriction (e.g., only /en/ pages)
        allowed_languages = scraping_config.get('allowed_languages', [])
        if allowed_languages:
            # Check if URL contains any of the allowed language paths
            has_allowed_lang = any(f'/{lang}/' in parsed.path for lang in allowed_languages)
            if not has_allowed_lang:
                self.logger.debug(f"Skipping non-English URL: {url}")
                return False
        
        # Check include patterns
        include_patterns = scraping_config.get('include_patterns', ['.*'])
        if not any(re.match(p, url) for p in include_patterns):
            return False
        
        # Check exclude patterns
        exclude_patterns = scraping_config.get('exclude_patterns', [])
        if any(re.match(p, url) for p in exclude_patterns):
            return False
        
        return True
    
    def _extract_content(self, soup: BeautifulSoup) -> str:
        """Extract main content from page using configured selectors."""
        content_config = self.config.get('content', {})
        
        # Remove unwanted elements first
        for selector in content_config.get('remove_selectors', []):
            for element in soup.select(selector):
                element.decompose()
        
        # Find main content using selectors
        content_element = None
        for selector in content_config.get('selectors', ['body']):
            content_element = soup.select_one(selector)
            if content_element:
                break
        
        if not content_element:
            content_element = soup.body or soup
        
        # Convert to markdown
        html_content = str(content_element)
        markdown_content = md(
            html_content,
            heading_style="ATX",
            bullets="-",
            strip=['script', 'style']
        )
        
        # Clean up excessive whitespace
        markdown_content = re.sub(r'\n{3,}', '\n\n', markdown_content)
        markdown_content = markdown_content.strip()
        
        return markdown_content
    
    def _extract_links(self, soup: BeautifulSoup, base_url: str) -> List[str]:
        """Extract all valid links from the page."""
        links = []
        for a_tag in soup.find_all('a', href=True):
            href = a_tag['href']
            # Convert relative URLs to absolute
            full_url = urljoin(base_url, href)
            # Only include http(s) URLs
            if full_url.startswith(('http://', 'https://')):
                links.append(full_url)
        return links
    
    def _scrape_page(self, url: str, depth: int) -> Optional[ScrapedPage]:
        """Scrape a single page and return its content."""
        try:
            timeout = self.config.get('scraping', {}).get('timeout_seconds', 30)
            response = self.session.get(url, timeout=timeout)
            response.raise_for_status()
            
            # Only process HTML content
            content_type = response.headers.get('content-type', '')
            if 'text/html' not in content_type:
                self.logger.debug(f"Skipping non-HTML content: {url}")
                return None
            
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Extract title
            title_tag = soup.find('title')
            title = title_tag.get_text().strip() if title_tag else url
            
            # Extract content
            content = self._extract_content(soup)
            
            page = ScrapedPage(
                url=url,
                title=title,
                content=content,
                depth=depth
            )
            
            self.logger.info(f"Scraped: {title[:50]}... ({url})")
            
            # Write to file immediately
            self._save_page_immediately(page)
            
            # Add to history
            self._add_to_history(url, title)
            
            return page
            
        except requests.RequestException as e:
            self.logger.error(f"Failed to scrape {url}: {e}")
            return None
    
    def _crawl(self, url: str, depth: int = 0) -> None:
        """Recursively crawl pages starting from URL."""
        scraping_config = self.config.get('scraping', {})
        max_depth = scraping_config.get('max_depth', 3)
        max_pages = scraping_config.get('max_pages', 100)
        delay = scraping_config.get('delay_seconds', 1)
        
        # Check limits
        if max_pages > 0 and len(self.scraped_pages) >= max_pages:
            return
        
        if depth > max_depth:
            return
        
        # Normalize URL for tracking
        normalized_url = self._normalize_url(url)
        
        # Skip if already visited in this run
        if normalized_url in self.visited_urls:
            return
        
        # Mark as visited
        self.visited_urls.add(normalized_url)
        
        # Print progress every 5 seconds
        current_time = time.time()
        if current_time - self._last_progress_time >= 5:
            self._last_progress_time = current_time
            print(f"\r⏳ Progress: {len(self.visited_urls)} visited | {self._skipped_count} skipped | {len(self.scraped_pages)} new | scanning...", end="", flush=True)
        
        # Check basic URL validity (domain, path restrictions)
        if not self._is_valid_url_basic(url):
            return
        
        # Check if in history (already scraped before)
        skip_scrape = scraping_config.get('skip_already_scraped', True) and self._is_in_history(url)
        if skip_scrape:
            self._skipped_count += 1
            if self._skipped_count <= 10 or self._skipped_count % 100 == 0:
                self.logger.debug(f"Skipping (in history): {url}")
        
        # Scrape the page content (only if not in history)
        page = None
        if not skip_scrape:
            page = self._scrape_page(url, depth)
            if page:
                # Store only metadata (not full content) to save memory
                self.scraped_pages.append(ScrapedPage(
                    url=page.url,
                    title=page.title,
                    content="",  # Don't store content in memory
                    depth=page.depth,
                    scraped_at=page.scraped_at
                ))
        
        # Respect rate limiting
        time.sleep(delay)
        
        # ALWAYS follow links to discover new pages (even if this page was skipped)
        if depth < max_depth:
            try:
                self.logger.debug(f"Fetching links from: {url}")
                response = self.session.get(url, timeout=scraping_config.get('timeout_seconds', 30))
                if response.status_code == 200 and 'text/html' in response.headers.get('content-type', ''):
                    soup = BeautifulSoup(response.text, 'html.parser')
                    links = self._extract_links(soup, url)
                    self.logger.debug(f"Found {len(links)} links at depth {depth}")
                    
                    for link in links:
                        if max_pages > 0 and len(self.scraped_pages) >= max_pages:
                            break
                        self._crawl(link, depth + 1)
                else:
                    self.logger.warning(f"Failed to get links: status={response.status_code}, content-type={response.headers.get('content-type', 'unknown')}")
                    
            except requests.RequestException as e:
                self.logger.warning(f"Request failed for {url}: {e}")
    
    def _is_valid_url_basic(self, url: str) -> bool:
        """Check basic URL validity (domain, path) without history check."""
        scraping_config = self.config.get('scraping', {})
        parsed = urlparse(url)
        
        # Check same domain restriction
        if scraping_config.get('same_domain_only', True):
            if parsed.netloc != self.base_domain:
                return False
        
        # Check base path restriction (only crawl URLs under the main URL)
        if scraping_config.get('restrict_to_base_path', True):
            if not parsed.path.startswith(self.base_path):
                return False
        
        # Check language restriction (e.g., only /en/ pages)
        allowed_languages = scraping_config.get('allowed_languages', [])
        if allowed_languages:
            has_allowed_lang = any(f'/{lang}/' in parsed.path for lang in allowed_languages)
            if not has_allowed_lang:
                return False
        
        # Check include patterns
        include_patterns = scraping_config.get('include_patterns', ['.*'])
        if not any(re.match(p, url) for p in include_patterns):
            return False
        
        # Check exclude patterns
        exclude_patterns = scraping_config.get('exclude_patterns', [])
        if any(re.match(p, url) for p in exclude_patterns):
            return False
        
        return True
    
    def _format_page_markdown(self, page: ScrapedPage) -> str:
        """Format a single page as markdown with metadata."""
        content_config = self.config.get('content', {})
        include_metadata = content_config.get('include_metadata', True)
        
        parts = []
        
        if include_metadata:
            parts.append(f"# {page.title}\n")
            parts.append(f"> **Source:** {page.url}")
            parts.append(f"> **Scraped:** {page.scraped_at.strftime('%Y-%m-%d %H:%M:%S')}\n")
        
        parts.append(page.content)
        parts.append("\n---\n")
        
        return "\n".join(parts)
    
    def _init_output_dir(self) -> Path:
        """Initialize output directory before crawling.
        
        Uses a consistent folder name based on domain + base_path so that
        repeated runs for the same URL will save to the same folder.
        """
        output_config = self.config.get('output', {})
        base_dir = Path(output_config.get('directory', './output'))
        
        # Create subfolder based on domain name if enabled
        if output_config.get('create_subfolder', True):
            domain = self.base_domain.replace('www.', '')
            safe_domain = re.sub(r'[^a-zA-Z0-9.-]', '_', domain)
            
            # Include base_path in folder name for uniqueness
            # e.g., mql5.com/en/docs → mql5.com_en_docs
            if self.base_path and self.base_path != '/':
                safe_path = re.sub(r'[^a-zA-Z0-9]', '_', self.base_path.strip('/'))
                subfolder_name = f"{safe_domain}_{safe_path}"
            else:
                subfolder_name = safe_domain
            
            output_dir = base_dir / subfolder_name
        else:
            output_dir = base_dir
        
        output_dir.mkdir(parents=True, exist_ok=True)
        self.logger.info(f"Output directory: {output_dir}")
        self._output_dir = output_dir
        
        # Count existing numbered .md files to continue numbering
        existing_files = list(output_dir.glob('[0-9][0-9][0-9]_*.md'))
        if existing_files:
            # Find the highest number
            max_num = 0
            for f in existing_files:
                try:
                    num = int(f.name[:3])
                    max_num = max(max_num, num)
                except ValueError:
                    pass
            self._page_count = max_num
            self.logger.info(f"Continuing numbering from: {max_num} (found {len(existing_files)} existing files)")
        
        return output_dir
    
    def _save_page_immediately(self, page: ScrapedPage) -> None:
        """Save a single page to file immediately after scraping."""
        if not self._output_dir:
            return
        
        output_config = self.config.get('output', {})
        self._page_count += 1
        
        if output_config.get('single_file', False):
            # Append to single file
            filename = output_config.get('filename', 'scraped_docs.md')
            output_path = self._output_dir / filename
            mode = 'a' if output_path.exists() else 'w'
            
            with open(output_path, mode, encoding='utf-8') as f:
                if mode == 'w':
                    # Write header on first page
                    f.write(f"# Scraped Documentation\n\n")
                    f.write(f"> Source: {self.config.get('main_url')}\n")
                    f.write(f"> Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
                    f.write("---\n\n")
                f.write(self._format_page_markdown(page))
        else:
            # Save as separate file
            safe_title = re.sub(r'[^a-zA-Z0-9-_]', '_', page.title)[:50]
            filename = f"{self._page_count:03d}_{safe_title}.md"
            output_path = self._output_dir / filename
            
            # Log the file being saved (show first 25 + ... + last 25 if long)
            if len(filename) > 55:
                display_name = f"{filename[:25]}...{filename[-25:]}"
            else:
                display_name = filename
            self.logger.info(f"Saving: {filename}")
            print(f"\r💾 Saved: {display_name}", end="", flush=True)
            
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(self._format_page_markdown(page))
        
        self.logger.debug(f"Saved: {output_path}")
    
    def _create_index_file(self) -> None:
        """Create an index file listing all scraped pages."""
        if not self._output_dir:
            return
        
        output_config = self.config.get('output', {})
        
        # Only create index for multi-file mode
        if output_config.get('single_file', False):
            return
        
        index_path = self._output_dir / '_INDEX.md'
        with open(index_path, 'w', encoding='utf-8') as f:
            f.write(f"# Documentation Index\n\n")
            f.write(f"> Source: {self.config.get('main_url')}\n")
            f.write(f"> Total Pages: {len(self.scraped_pages)}\n")
            f.write(f"> Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write("## Pages\n\n")
            
            for i, page in enumerate(self.scraped_pages, 1):
                safe_title = re.sub(r'[^a-zA-Z0-9-_]', '_', page.title)[:50]
                filename = f"{i:03d}_{safe_title}.md"
                f.write(f"{i}. [{page.title}]({filename})\n")
        
        self.logger.info(f"Created index: {index_path}")
    
    def _init_git_repo(self) -> None:
        """Initialize output directory as a Git repository."""
        output_config = self.config.get('output', {})
        
        if not output_config.get('init_git_repo', False):
            return
        
        if not hasattr(self, '_output_dir'):
            return
        
        output_dir = self._output_dir
        domain = self.base_domain.replace('www.', '')
        
        try:
            # Create README for the output repo
            readme_content = f"""# {domain} Documentation

Scraped documentation from [{domain}]({self.config.get('main_url')}) for LLM RAG context.

## Stats

- **Source:** {self.config.get('main_url')}
- **Pages:** {len(self.scraped_pages)}
- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

## Usage

This documentation is formatted as markdown for use with LLM models as RAG (Retrieval-Augmented Generation) context.

## Files

"""
            # List files
            for f in sorted(output_dir.glob('*.md')):
                readme_content += f"- [{f.name}]({f.name})\n"
            
            readme_path = output_dir / 'README.md'
            if not readme_path.exists():
                with open(readme_path, 'w', encoding='utf-8') as f:
                    f.write(readme_content)
            
            # Create .gitignore
            gitignore_path = output_dir / '.gitignore'
            with open(gitignore_path, 'w', encoding='utf-8') as f:
                f.write(".DS_Store\n*.log\n")
            
            # Initialize git repo
            subprocess.run(['git', 'init'], cwd=output_dir, capture_output=True)
            subprocess.run(['git', 'add', '.'], cwd=output_dir, capture_output=True)
            subprocess.run(
                ['git', 'commit', '-m', f'Add scraped docs from {domain}'],
                cwd=output_dir,
                capture_output=True
            )
            
            self.logger.info(f"Initialized Git repo in: {output_dir}")
            self.logger.info(f"To push: cd {output_dir} && git remote add origin <repo-url> && git push -u origin main")
            
        except Exception as e:
            self.logger.warning(f"Failed to initialize Git repo: {e}")
    
    def run(self) -> None:
        """Run the scraper."""
        main_url = self.config.get('main_url')
        if not main_url:
            self.logger.error("No main_url specified in config!")
            return
        
        # Set base domain and path
        parsed = urlparse(main_url)
        self.base_domain = parsed.netloc
        self.base_path = parsed.path.rstrip('/')  # Store base path for restriction
        
        # Initialize history file (domain-specific)
        safe_domain = re.sub(r'[^a-zA-Z0-9.-]', '_', self.base_domain.replace('www.', ''))
        self._history_file = Path(f".history_{safe_domain}.json")
        self._load_history()
        
        self.logger.info(f"Starting scrape from: {main_url}")
        self.logger.info(f"Base domain: {self.base_domain}")
        self.logger.info(f"Base path: {self.base_path} (will only scrape URLs under this path)")
        self.logger.info(f"History file: {self._history_file}")
        
        # Initialize output directory BEFORE crawling
        self._init_output_dir()
        
        # Start crawling (pages are saved immediately as they're scraped)
        start_time = time.time()
        self._crawl(main_url)
        elapsed_time = time.time() - start_time
        
        # Format elapsed time
        if elapsed_time < 60:
            elapsed_str = f"{elapsed_time:.1f}s"
        elif elapsed_time < 3600:
            mins = int(elapsed_time // 60)
            secs = int(elapsed_time % 60)
            elapsed_str = f"{mins}m {secs}s"
        else:
            hours = int(elapsed_time // 3600)
            mins = int((elapsed_time % 3600) // 60)
            elapsed_str = f"{hours}h {mins}m"
        
        # Clear the progress line
        print()  # New line after progress
        
        if not self.scraped_pages:
            if self._skipped_count > 0:
                self.logger.info(f"✓ All pages already scraped! Nothing new to scrape.")
                self.logger.info(f"  - URLs skipped (already in history): {self._skipped_count}")
                self.logger.info(f"  - Total in history: {len(self._history)}")
                self.logger.info(f"  - Elapsed time: {elapsed_str}")
                self.logger.info(f"  - Use --clear-history to force re-scrape")
            else:
                self.logger.warning("No pages were scraped! Check your URL and config.")
            return
        
        # Create index file for multi-file mode
        self._create_index_file()
        
        # Initialize git repo if enabled
        self._init_git_repo()
        
        self.logger.info(f"✓ Scraping complete!")
        self.logger.info(f"  - New pages scraped: {len(self.scraped_pages)}")
        self.logger.info(f"  - URLs skipped (already scraped): {self._skipped_count}")
        self.logger.info(f"  - Total in history: {len(self._history)}")
        self.logger.info(f"  - Elapsed time: {elapsed_str}")
        self.logger.info(f"  - Log file: logs/scraper_{self.run_timestamp}.log")
    
    def import_from_output(self, output_dir: str) -> int:
        """Import URLs from existing output files into history.
        
        Scans markdown files in the output directory, extracts URLs from
        the '> **Source:**' metadata line, and adds them to history.
        
        Returns the number of URLs imported.
        """
        output_path = Path(output_dir)
        if not output_path.exists():
            self.logger.error(f"Output directory not found: {output_dir}")
            return 0
        
        # We need to know the domain for the history file
        # Try to extract from first markdown file
        domain = None
        imported = 0
        
        # Find all markdown files
        md_files = list(output_path.rglob('*.md'))
        self.logger.info(f"Found {len(md_files)} markdown files in {output_dir}")
        
        for md_file in md_files:
            try:
                with open(md_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                # Extract URL from metadata (> **Source:** URL)
                match = re.search(r'>\s*\*\*Source:\*\*\s*(https?://[^\s\n]+)', content)
                if match:
                    url = match.group(1).strip()
                    
                    # Get domain from first URL
                    if domain is None:
                        parsed = urlparse(url)
                        domain = parsed.netloc
                        safe_domain = re.sub(r'[^a-zA-Z0-9.-]', '_', domain.replace('www.', ''))
                        self._history_file = Path(f".history_{safe_domain}.json")
                        self._load_history()
                        self.logger.info(f"Detected domain: {domain}")
                        self.logger.info(f"History file: {self._history_file}")
                    
                    # Extract title from first heading
                    title_match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
                    title = title_match.group(1) if title_match else md_file.stem
                    
                    # Add to history if not already there
                    normalized = self._normalize_url(url)
                    if normalized not in self._history:
                        self._history[normalized] = {
                            'title': title,
                            'scraped_at': datetime.now().isoformat(),
                            'run': 'imported',
                            'source_file': str(md_file.name)
                        }
                        imported += 1
                        
            except Exception as e:
                self.logger.warning(f"Error processing {md_file}: {e}")
        
        # Save history
        if imported > 0:
            self._save_history()
            self.logger.info(f"Imported {imported} URLs to history")
            self.logger.info(f"Total URLs in history: {len(self._history)}")
        else:
            self.logger.info("No new URLs to import (all already in history or no URLs found)")
        
        return imported


def main():
    """Main entry point."""
    import argparse
    
    parser = argparse.ArgumentParser(description='Web scraper for LLM RAG context')
    parser.add_argument(
        '-c', '--config',
        default='config.yaml',
        help='Path to config file (default: config.yaml)'
    )
    parser.add_argument(
        '-u', '--url',
        help='Override main_url from config'
    )
    parser.add_argument(
        '--import-history',
        metavar='OUTPUT_DIR',
        help='Import URLs from existing output directory into history (skip re-scraping)'
    )
    parser.add_argument(
        '--clear-history',
        action='store_true',
        help='Clear the history file (force re-scrape all URLs)'
    )
    args = parser.parse_args()
    
    scraper = WebScraper(args.config)
    
    # Handle import-history command
    if args.import_history:
        scraper.import_from_output(args.import_history)
        return
    
    # Handle clear-history command
    if args.clear_history:
        main_url = args.url or scraper.config.get('main_url')
        if main_url:
            parsed = urlparse(main_url)
            safe_domain = re.sub(r'[^a-zA-Z0-9.-]', '_', parsed.netloc.replace('www.', ''))
            history_file = Path(f".history_{safe_domain}.json")
            if history_file.exists():
                history_file.unlink()
                print(f"Cleared history: {history_file}")
            else:
                print(f"No history file found: {history_file}")
        return
    
    # Override URL if provided
    if args.url:
        scraper.config['main_url'] = args.url
    
    scraper.run()


if __name__ == '__main__':
    main()
