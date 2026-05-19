## Deploy Configuration (configured by /setup-deploy)
- Platform: Render
- Production URL: https://news-reader.onrender.com
- Deploy workflow: auto-deploy on push to main
- Deploy status command: HTTP health check
- Merge method: merge
- Project type: web app
- Post-deploy health check: https://news-reader.onrender.com

### Custom deploy hooks
- Pre-merge: none
- Deploy trigger: automatic on push to main
- Deploy status: poll production URL
- Health check: https://news-reader.onrender.com
