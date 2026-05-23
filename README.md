# Web Scraper for LLM RAG Context

**Author:** Sevendi Eldrige Rifki Poluan (May 2026)

A configurable web scraper that converts documentation websites into clean markdown files, optimized for use as RAG (Retrieval-Augmented Generation) context for LLMs.

## Features

- 📄 Converts HTML to clean markdown
- 🔗 Recursive link crawling with depth control
- ⚙️ YAML configuration for easy customization
- 🎯 CSS selector-based content extraction
- 🚫 Configurable URL filtering (include/exclude patterns)
- 📊 Rate limiting to respect server resources
- 📁 Single file or multiple file output modes
- 🔄 **History tracking** - skip already scraped URLs across runs
- 📝 **Timestamped logs** - separate log file for each run

## Installation

```bash
pip install -r requirements.txt
```

## Usage

1. Edit `config.yaml` to set your target URL and preferences:

```yaml
main_url: "https://docs.example.com"
output:
  directory: "./output"
  single_file: true
  filename: "docs.md"
```

2. Run the scraper:

```bash
python scraper.py
```

Or override the URL via command line:

```bash
python scraper.py --url "https://other-docs.com"
```

## Command Line Options

| Option | Description |
|--------|-------------|
| `-c, --config` | Path to config file (default: config.yaml) |
| `-u, --url` | Override main_url from config |
| `--import-history <dir>` | Import URLs from existing output directory into history |
| `--clear-history` | Clear the history file (force re-scrape all URLs) |

### Resumable Scraping

The scraper tracks all scraped URLs in a history file (`.history_<domain>.json`). When you run the scraper again, it automatically skips URLs that were already scraped.

**Import existing output into history:**
```bash
# If you have existing scraped files, import them to avoid re-scraping
python scraper.py --import-history output/mql5.com_20260518_215532/
```

**Clear history to force re-scrape:**
```bash
python scraper.py --clear-history
python scraper.py
```

**Example workflow for incremental scraping:**
```bash
# Day 1: Initial scrape
python scraper.py

# Day 2: Run again - only NEW pages are scraped
python scraper.py

# Output shows:
# - New pages scraped: 15
# - URLs skipped (already scraped): 342
# - Total in history: 357
```

### Log Files

Each run creates a separate timestamped log file in `logs/`:
```
logs/
├── scraper_20260518_143022.log
├── scraper_20260519_091532.log
└── scraper_20260521_154201.log
```

## Configuration Options

| Option | Description |
|--------|-------------|
| `main_url` | Starting URL for scraping |
| `output.directory` | Base output directory |
| `output.create_subfolder` | Create timestamped subfolder per website |
| `output.single_file` | Combine all pages into one file |
| `output.init_git_repo` | Initialize output as separate Git repo |
| `scraping.max_pages` | Maximum pages to scrape (0 = unlimited) |
| `scraping.max_depth` | How deep to follow links |
| `scraping.delay_seconds` | Delay between requests |
| `scraping.skip_already_scraped` | Skip URLs scraped in previous runs (default: true) |
| `scraping.restrict_to_base_path` | Only scrape URLs under the main_url path |
| `scraping.allowed_languages` | List of language codes to allow (e.g., `["en"]`) |
| `content.selectors` | CSS selectors for main content |
| `content.remove_selectors` | Elements to remove (nav, ads, etc.) |

### URL Restrictions

To only scrape English pages and stay within the main URL path:

```yaml
scraping:
  same_domain_only: true          # Stay on same domain
  restrict_to_base_path: true     # Only URLs under main_url path
  allowed_languages:              # Only these languages
    - "en"                        # Matches /en/ in URL path
```

**Example:** If `main_url: "https://www.mql5.com/en/docs"`:
- ✅ `https://www.mql5.com/en/docs/basis` - scraped (under base path, English)
- ❌ `https://www.mql5.com/ru/docs/basis` - skipped (Russian)
- ❌ `https://www.mql5.com/en/articles` - skipped (outside /en/docs path)

## Output Structure

The scraper creates organized output folders:

```
web-scraping-for-llm/
├── .history_mql5.com.json        # Tracks scraped URLs (per domain)
├── logs/
│   ├── scraper_20260518_143022.log
│   └── scraper_20260521_154201.log
├── output/
│   ├── docs.example.com_20260518_143022/
│   │   ├── .git/                 # Initialized as separate repo
│   │   ├── .gitignore
│   │   ├── README.md             # Auto-generated repo README
│   │   └── scraped_docs.md       # Scraped content
│   └── api.another-site.com_20260518_150511/
│       └── ...
├── config.yaml
└── scraper.py
```

Each scraped website gets its own timestamped subfolder. When `init_git_repo: true`, the folder is initialized as a separate Git repo ready to push:

```bash
cd output/docs.example.com_20260518_143022
git remote add origin <your-docs-repo-url>
git push -u origin main
```

Perfect for feeding into LLM context or building a RAG knowledge base!
