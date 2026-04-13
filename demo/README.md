# Demo Cases

Serve `tests/demo_sites` locally, then use `demo/manifest.json` to seed cases into the API.

Suggested local site server:

```bash
python -m http.server 8766 --directory tests/demo_sites
```

Then each case website resolves to `http://127.0.0.1:8766/<website_path>`.
