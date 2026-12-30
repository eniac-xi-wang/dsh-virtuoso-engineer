# Virtuoso Harness — Interactive Homepage (`website/`)

Zero-build, static ES-module landing page for **Virtuoso Harness**, powered by real TSMC 65nm silicon showcase artifacts (`fc_ota_20m`).

## Local Preview

```bash
python3 -m http.server 8765 --directory website
# Open http://127.0.0.1:8765
```

## Deployment (Zero Build Step Required)

This directory is 100% self-contained static HTML5 / CSS3 / ES Modules (`index.html`, `styles.css`, `js/`, `data/`, `assets/`) with zero `node_modules` or bundler dependencies.

- **GitHub Pages (Automated)**: `.github/workflows/pages.yml` is already included. In repository **Settings → Pages**, set **Source** to **GitHub Actions** and push to `main` (or trigger the workflow manually).
- **Vercel / Cloudflare Pages / Netlify**: Set **Root / Publish Directory** to `website`, leave **Build Command** empty, and deploy.
