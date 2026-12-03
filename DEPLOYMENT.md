# Deployment

EcoThread has three deployment targets. GitHub Pages deploys the static root site, Vercel serves the Flask web interface, and Cloudflare Workers serves a lightweight Python JSON API. The reported CO₂ value is an estimate—not a measurement. Payment routes run only in the Vercel Flask app and require provider configuration.

## GitHub Pages (static site)

The workflow in `.github/workflows/jekyll-gh-pages.yml` builds the repository root with Jekyll and deploys it to <https://mallikgroup-for-humanity.github.io/EcoThread/>. A push to `main` triggers deployment; the workflow can also be started manually from the GitHub Actions tab.

GitHub Pages only serves static files and does not run the Flask application. The root `index.html` code scanner works as a static demo, but its PayPal/API routes require the Vercel Flask app. A PR is not published to Pages; merge to `main` to trigger the production Pages workflow, or run that workflow manually from Actions.

## Vercel (web interface)

1. In Vercel, import `Mallikgroup-for-Humanity/EcoThread` and keep the project root at the repository root.
2. Use the `Other` framework preset. `vercel.json` routes requests to `api/index.py`; Vercel installs runtime packages from `requirements.txt`.
3. If the Vercel project is linked to GitHub, pull requests and branches receive Preview deployments and merges to `main` create Production deployments. Confirm the repository is connected in Vercel's Git settings; this repository cannot configure Vercel account access or secrets.
4. Open `/app` on the Vercel deployment for the customer-facing scanner and PayPal checkout. The bare root `/` is the Flask review form.

The analyzer works without payment credentials. To enable one-time PayPal Pro checkout at `/app`, add these server-side variables in Vercel's Project Settings → Environment Variables:

- `PAYPAL_CLIENT_ID`
- `PAYPAL_SECRET`
- `PRO_PRICE_USD` (positive USD amount with up to two decimal places)
- `PRO_CODE_SECRET` (a strong, private signing secret)
- `PAYPAL_MODE=live` for production; omit it or set it to `sandbox` for sandbox checkout

Set the live credentials and exact `PAYPAL_MODE=live` value for Production only. Configure Preview with PayPal sandbox credentials and use a separate signing secret; never copy live secrets into Preview. PayPal captures are verified server-side and return a receipt plus a 30-day browser-local Pro code. Customers can retry activation for the same order if confirmation is interrupted. Aani/Botim transfers are manual: confirm the AED amount and verify the receipt before issuing a code. Never expose payment secrets in browser code or commit them to the repository. This checkout does not activate account-backed API plans; the separate Stripe API flow is not fully configured for serverless persistence.

To run checks locally before opening a PR:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests
node tests/test_optimizer.js
```

The CLI (`main.py`) is not part of the serverless web deployment.

## Cloudflare Workers (JSON API)

The Worker is implemented separately from Flask because Cloudflare Workers does not run the Vercel/Flask application entrypoint. It provides `GET /` and `GET /health` health checks, plus `POST /analyze`.

Requirements: a current `uv` installation and Cloudflare account authenticated with Wrangler.

```bash
uv sync
uv run pywrangler dev
```

Deploy with:

```bash
uv run pywrangler deploy
```

Example request:

```bash
curl -X POST https://<your-worker>.<your-subdomain>.workers.dev/analyze \
  -H 'content-type: application/json' \
  --data '{"code":"for x in xs:\n    for y in ys:\n        pass"}'
```

The API expects a JSON object with a string `code` field and limits source input to 64 KiB. Invalid JSON, Python syntax errors, unsupported routes, and oversized payloads return JSON error responses. Cloudflare's `wrangler.jsonc` selects the Python Worker entry point and enables the Python Workers compatibility flag.


---
©Nirajmallik@hub
