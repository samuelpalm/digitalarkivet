#!/usr/bin/env python3
"""
digitalarkivet-plugin/plugin.py

Minimal script to download the image from a single Digitalarkivet media page URL.

Requirements (install with pip if needed):
  - Python 3.12
  - requests
  - beautifulsoup4

Usage:
  - There is no CLI. Edit the SAMPLE_URL variable below to point to the Digitalarkivet media page you want
    to download (example: https://media.digitalarkivet.no/view/281613/1697).
  - Run the script with the python interpreter: python plugin.py

Behavior:
  1. Downloads the HTML for the provided page URL.
  2. Attempts to locate the best candidate image URL using a set of heuristics:
     - Open Graph meta tag (og:image)
     - link rel="image_src"
     - any <img> tags likely to be the page image (by class/id hints)
     - fall back to the largest discovered image on the page (by file size or pixel hints if available)
  3. Downloads the image and saves it into an "output" directory next to this script.
  4. Prints debugging information along the way.

Notes and constraints:
  - Single-file implementation, no classes, no GUI, no CLI parsing.
  - Focused on just one page (no pagination or multi-page downloads).
  - Error handling is conservative and prints helpful messages.

"""

# Standard library imports
import os
import sys
import traceback
from urllib.parse import urljoin, urlparse

# Third-party imports
import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Configuration - edit SAMPLE_URL to point to the Digitalarkivet page you want.
# ---------------------------------------------------------------------------
SAMPLE_URL = "https://media.digitalarkivet.no/view/281613/1697"
# ---------------------------------------------------------------------------


def debug(msg: str) -> None:
    """Print debug information to stdout in a consistent format."""
    print(f"[DEBUG] {msg}")


def safe_get(url: str, *, stream: bool = False, timeout: int = 15) -> requests.Response | None:
    """Perform an HTTP GET with basic error handling and return the Response or None.

    Parameters:
      - url: The URL to GET
      - stream: If True, stream the response (useful for large binary downloads)
      - timeout: seconds before timeout
    """
    debug(f"Fetching URL: {url}")
    headers = {
        "User-Agent": "digitalarkivet-plugin/1.0 (+https://github.com/)"
    }
    try:
        r = requests.get(url, headers=headers, timeout=timeout, stream=stream)
        r.raise_for_status()
        debug(f"Received response: {r.status_code} {r.reason}")
        return r
    except requests.RequestException as e:
        debug(f"Network error when fetching {url}: {e}")
        return None


def find_image_url_from_html(page_url: str, html: str) -> str | None:
    """Try a set of heuristics to find the most likely image URL on a Digitalarkivet page.

    Heuristics (in order):
      1. <meta property="og:image" content="..."> or similar
      2. <link rel="image_src" href="...">
      3. <img> elements with likely ids/classes
      4. The largest <img> by filesize (best-effort: tries to get Content-Length)

    Returns an absolute URL or None if nothing found.
    """
    soup = BeautifulSoup(html, "html.parser")

    # 1) Open Graph
    og = soup.find("meta", property="og:image")
    if og and og.get("content"):
        debug("Found og:image meta tag")
        return urljoin(page_url, og["content"].strip())

    # sometimes it's name="twitter:image"
    tw = soup.find("meta", attrs={"name": "twitter:image"})
    if tw and tw.get("content"):
        debug("Found twitter:image meta tag")
        return urljoin(page_url, tw["content"].strip())

    # 2) link rel=image_src
    link_img = soup.find("link", rel=lambda x: x and "image" in x)
    if link_img and link_img.get("href"):
        debug("Found link rel=image_src (or similar)")
        return urljoin(page_url, link_img["href"].strip())

    # 3) Search for <img> tags likely to be the main image.
    candidates = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-original")
        if not src:
            continue
        src = src.strip()
        # Heuristic: if id/class contains these words, it's probably the main image
        attrs = " ".join(filter(None, [img.get("id"), img.get("class") and " ".join(img.get("class"))]))
        attrs_lower = attrs.lower()
        if any(k in attrs_lower for k in ("image", "media", "viewer", "photo", "main", "object")):
            debug(f"Found <img> with matching id/class hint: id/class={attrs}")
            candidates.insert(0, urljoin(page_url, src))
        else:
            candidates.append(urljoin(page_url, src))

    # If we found any candidates from heuristics above, return the first
    if candidates:
        debug(f"Candidate images found: {len(candidates)}")
        return candidates[0]

    # 4) As a last resort, consider any image on the page and pick the largest by Content-Length
    imgs = [urljoin(page_url, (img.get("src") or img.get("data-src") or "").strip()) for img in soup.find_all("img") if (img.get("src") or img.get("data-src"))]
    imgs = [u for u in imgs if u]
    if not imgs:
        debug("No <img> tags found on the page")
        return None

    debug(f"Found {len(imgs)} <img> tags; attempting to pick the largest by Content-Length header")
    best = None
    best_size = -1
    for u in imgs:
        try:
            head = requests.head(u, allow_redirects=True, timeout=10, headers={"User-Agent": "digitalarkivet-plugin/1.0"})
            if head.status_code == 200:
                cl = head.headers.get("Content-Length")
                if cl and cl.isdigit():
                    size = int(cl)
                    debug(f"Image {u} Content-Length={size}")
                    if size > best_size:
                        best_size = size
                        best = u
        except requests.RequestException:
            debug(f"HEAD request failed for {u}; skipping")
            continue
    if best:
        debug(f"Selected largest image by Content-Length: {best} ({best_size} bytes)")
        return best

    # If all else fails, return the first image URL
    debug("Falling back to the first <img> src on the page")
    return imgs[0] if imgs else None


def sanitize_filename_from_url(url: str) -> str:
    """Return a safe filename extracted from the URL path or query.

    Very basic sanitization: take the last path segment, but fallback to a full-URL-derived name.
    """
    parsed = urlparse(url)
    path = parsed.path or ""
    name = os.path.basename(path)
    if not name:
        # fallback: use netloc + path replaced
        name = parsed.netloc + parsed.path.replace("/", "_")
    # Strip query and fragment; if name is still empty, use a fixed name
    name = name.split("?")[0].split("#")[0]
    if not name:
        name = "downloaded_image"
    # Ensure no path traversal
    name = name.replace("..", "")
    # Very simple: allow only a safe subset of characters
    safe_chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._"
    safe_name = "".join(c for c in name if c in safe_chars)
    if not safe_name:
        safe_name = "image"
    return safe_name


def save_bytes_to_file(data: bytes, directory: str, filename: str) -> str:
    """Save bytes to directory/filename. Create directory if needed. Return full path."""
    os.makedirs(directory, exist_ok=True)
    full_path = os.path.join(directory, filename)
    debug(f"Saving to {full_path}")
    try:
        with open(full_path, "wb") as f:
            f.write(data)
        debug("Save successful")
        return full_path
    except OSError as e:
        debug(f"Failed to save file {full_path}: {e}")
        raise


def download_image(image_url: str) -> bytes | None:
    """Download binary data for image_url. Return bytes or None on failure."""
    debug(f"Starting download of image: {image_url}")
    resp = safe_get(image_url, stream=True)
    if resp is None:
        debug("Failed to fetch image URL")
        return None

    # Read content in chunks to avoid using too much memory for huge images
    try:
        chunks = []
        for chunk in resp.iter_content(chunk_size=8192):
            if chunk:
                chunks.append(chunk)
        data = b"".join(chunks)
        debug(f"Downloaded {len(data)} bytes")
        return data
    except requests.RequestException as e:
        debug(f"Error while streaming image: {e}")
        return None


def download_image_from_page(page_url: str, *, output_dir: str = "output") -> str | None:
    """Coordinates the process: fetch HTML, find image URL, download it, save to output_dir. Returns saved path or None."""
    print(f"Starting download for page: {page_url}")

    # 1) Download HTML
    r = safe_get(page_url, timeout=15)
    if r is None:
        print("Failed to download page HTML; aborting.")
        return None

    html = r.text

    # 2) Find the image URL
    try:
        image_url = find_image_url_from_html(page_url, html)
    except Exception as e:
        debug(f"Exception while parsing HTML: {e}")
        traceback.print_exc()
        image_url = None

    if not image_url:
        print("Could not locate an image URL on the page.")
        return None

    print(f"Located image URL: {image_url}")

    # 3) Download the image
    image_bytes = download_image(image_url)
    if image_bytes is None:
        print("Failed to download image data.")
        return None

    # 4) Save locally
    filename = sanitize_filename_from_url(image_url)
    # Ensure filename has a likely extension: try to infer from content-type
    ext = None
    try:
        # The download_image used a streaming GET; try a HEAD to get content-type
        h = requests.head(image_url, allow_redirects=True, timeout=10, headers={"User-Agent": "digitalarkivet-plugin/1.0"})
        if h is not None and h.status_code == 200:
            ct = h.headers.get("Content-Type", "")
            debug(f"HEAD Content-Type: {ct}")
            if "/" in ct:
                subtype = ct.split("/")[-1].split(";")[0]
                # basic mapping
                if subtype in ("jpeg", "jpg"):
                    ext = ".jpg"
                elif subtype in ("png",):
                    ext = ".png"
                elif subtype in ("gif",):
                    ext = ".gif"
                elif subtype in ("tiff", "tif"):
                    ext = ".tif"
    except requests.RequestException:
        debug("HEAD request to infer content-type failed; continuing without extension mapping")

    if not os.path.splitext(filename)[1] and ext:
        filename = filename + ext

    # Avoid overwriting an existing file by adding a counter if needed
    out_path = os.path.join(output_dir, filename)
    base, extension = os.path.splitext(out_path)
    counter = 1
    while os.path.exists(out_path):
        out_path = f"{base}_{counter}{extension}"
        counter += 1

    try:
        saved = save_bytes_to_file(image_bytes, output_dir, os.path.basename(out_path))
        print(f"Saved image to: {saved}")
        return saved
    except Exception:
        print("Failed to save downloaded image.")
        traceback.print_exc()
        return None


# ---------------------------------------------------------------------------
# Run an example when executed. There is no CLI; edit SAMPLE_URL above to choose
# which page to download.
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("digitalarkivet-plugin starting...")
    print("This script has no CLI. Edit SAMPLE_URL inside the file to change the page to download.")
    try:
        saved = download_image_from_page(SAMPLE_URL)
        if saved:
            print("Done.")
        else:
            print("No file was saved.")
    except Exception as e:
        print("An unexpected error occurred:")
        traceback.print_exc()
        sys.exit(1)
