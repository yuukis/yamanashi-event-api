"""Export the API document (ReDoc) as a standalone HTML file.

Usage: python -m scripts.export_docs [output path]
"""

import html
import json
import sys
from pathlib import Path

from app.main import app

# Pinned on purpose: without a version the CDN serves the latest release, and
# ReDoc 3 no longer defines the `Redoc` global this page uses.
REDOC_URL = "https://cdn.jsdelivr.net/npm/redoc@2.5.4/bundles/redoc.standalone.js"

HTML_TEMPLATE = """<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title} - ReDoc</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="shortcut icon" href="https://fastapi.tiangolo.com/img/favicon.png">
    <style>
        body {{
            margin: 0;
            padding: 0;
        }}
    </style>
</head>
<body>
    <div id="redoc-container"></div>
    <script src="{redoc_url}"></script>
    <script>
        var spec = {spec};
        Redoc.init(spec, {{}}, document.getElementById("redoc-container"));
    </script>
</body>
</html>
"""


def render(spec: dict) -> str:
    return HTML_TEMPLATE.format(
        title=html.escape(spec["info"]["title"]),
        redoc_url=REDOC_URL,
        # A "</script>" in a description must not end the script element.
        spec=json.dumps(spec).replace("<", "\\u003c"),
    )


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "site/index.html")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(app.openapi()), encoding="utf-8")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
