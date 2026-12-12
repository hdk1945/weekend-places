import json
import os
import re
import subprocess
import sys
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]


def image_address(value):
    url = urlsplit(value)
    if url.scheme in ("http", "https") and url.hostname:
        return value
    if url.scheme or url.netloc or url.path.startswith("/"):
        raise ValueError("expected a public http(s) URL or a repository-relative image path")

    path = (ROOT / unquote(url.path)).resolve()
    if not path.is_relative_to(ROOT) or not path.is_file():
        raise ValueError("local image file does not exist in the repository")
    return path.as_uri()


def collect_places(text, source, images, errors):
    try:
        data = json.loads(text)
    except ValueError as error:
        errors.append(f"{source}: invalid JSON ({error})")
        return

    places = data.get("places") if isinstance(data, dict) else None
    if not isinstance(places, list):
        errors.append(f"{source}: places must be an array")
        return

    for index, place in enumerate(places):
        label = f"{source} places[{index}]"
        if not isinstance(place, dict):
            errors.append(f"{label}: expected a place object")
            continue
        if isinstance(place.get("name"), str) and place["name"].strip():
            label += f" ({place['name']!r})"

        for field in ("region", "name", "desc"):
            value = place.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{label}: {field} must be a non-empty string")
        if not isinstance(place.get("indoor"), bool):
            errors.append(f"{label}: indoor must be true or false")

        image = place.get("image")
        if not isinstance(image, str) or not image.strip():
            errors.append(f"{label}: image must contain an image address")
            continue
        try:
            address = image_address(image)
        except ValueError as error:
            errors.append(f"{label}: image {image!r} ({error})")
            continue
        images.setdefault(address, []).append(label)


def failed_images(addresses):
    tags = "\n".join(f'<img src="{escape(url, quote=True)}">' for url in addresses)
    script = """
<script>
window.addEventListener("load", () => {
  const failed = [];
  Array.from(document.images).forEach((image, index) => {
    if (!image.complete || !image.naturalWidth) failed.push(index);
  });
  document.body.dataset.failed = failed.join(",");
});
</script>
"""
    with TemporaryDirectory(prefix="place-image-check-") as directory:
        page = Path(directory) / "images.html"
        page.write_text("<!doctype html><html><body>" + tags + script + "</body></html>",
                        encoding="utf-8")
        browser = subprocess.run(
            [
                os.environ.get("CHROME_BIN", "google-chrome"),
                "--headless",
                "--no-first-run",
                "--disable-background-networking",
                f"--user-data-dir={directory}/chrome",
                "--dump-dom",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=90,
        )
    result = re.search(r'<body data-failed="([0-9,]*)">', browser.stdout)
    if result is None:
        raise RuntimeError("Chrome did not report image load results")
    return [addresses[int(index)] for index in result[1].split(",") if index]


def main():
    images = {}
    errors = []
    collect_places((ROOT / "data/places.json").read_text(encoding="utf-8"),
                   "data/places.json", images, errors)
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    snapshot = re.search(r'<script id="places-data" type="application/json">(.*?)</script>',
                         html, re.DOTALL)
    if snapshot is None:
        errors.append("index.html: missing embedded places-data JSON")
    else:
        collect_places(snapshot[1], "index.html places-data", images, errors)

    if images:
        try:
            for url in failed_images(list(images)):
                errors.append(f"{', '.join(images[url])}: Chrome could not load image {url!r}")
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            errors.append(f"Could not complete the Chrome image check: {error}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Place fields passed. Chrome loaded {len(images)} unique images.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
