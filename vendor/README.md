# Vendored Pure-Python Packages

Mac Agent maintains **zero external pip runtime dependencies** by bundling only the two small pure-Python packages below under `vendor/`:

| Package | Version | License | Upstream Source | Purpose |
| --- | --- | --- | --- | --- |
| `pypdf` | `6.14.2` | BSD-3-Clause | https://github.com/py-pdf/pypdf | Offline PDF text reading, page inspection, merging, splitting, and image-to-PDF assembly |
| `typing_extensions` | `4.16.0` | PSF-2.0 | https://github.com/python/typing_extensions | Typing backports imported by `pypdf` on Python 3.9 / 3.10 (with a lightweight stdlib shim fallback in `agent/__init__.py`) |

## Updating Vendored Copies

To refresh vendored libraries cleanly without adding runtime pip dependencies:

```zsh
pip3 install --no-deps --target ./vendor pypdf typing_extensions
```

Always run `python3 -m unittest discover -s tests -v` on both Python 3.9 and Python 3.12 after updating.
