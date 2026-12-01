# Tuxedo parts bot

WhatsApp → Claude → Smartsheet (Parts on Hand). The mechanic texts photos of parts and where they're stored; the bot asks for anything missing, reads back a summary, and logs the confirmed part with its photos. It leaves **Processed** unchecked so the regular sheet review does the equipment matching.

## How it works

- `main.py` is the webhook. It checks Meta's signature, ignores numbers not in `ALLOWED_NUMBERS`, skips Meta retries, and waits 4 seconds so a burst of photos gets one answer.
- `agent.py` holds the Claude prompt and tools: `search_parts`, `add_part`, `update_part`, and web search for unknown part numbers.
- `sheet.py` handles Smartsheet: writing rows and attaching photos. It never writes to formula columns or Processed.
- `transcribe.py` turns voice notes into text with Google Speech-to-Text (Spanish or English, up to about 1 minute).
- `store.py` keeps conversation memory in Firestore. A conversation resets after 3 quiet hours.

## Environment

| Variable | What |
|---|---|
| `WA_TOKEN` | WhatsApp access token. Temporary from Meta to start; use a System User token for production. |
| `WA_PHONE_NUMBER_ID` | From the WhatsApp > API Setup page. |
| `WA_VERIFY_TOKEN` | Any random string you make up; it must match what you enter in Meta's webhook setup. |
| `WA_APP_SECRET` | Meta app > Settings > Basic > App secret. |
| `ANTHROPIC_API_KEY` | Claude API key. |
| `SMARTSHEET_TOKEN` | Smartsheet API token. |
| `ALLOWED_NUMBERS` | Comma-separated numbers with country code, no +, e.g. `19705551234,19705559876`. |
| `PARTS_SHEET_ID` | Defaults to the Parts on Hand sheet. |
| `CLAUDE_MODEL` | Defaults to `claude-sonnet-5-5`. |
| `GRAPH_VERSION` | Meta Graph API version, default `v23.0`. Set it to the version shown in your Meta dashboard. |

## Deploy (Google Cloud)

```bash
gcloud config set project YOUR_PROJECT
gcloud services enable run.googleapis.com firestore.googleapis.com speech.googleapis.com \
  secretmanager.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com
gcloud firestore databases create --location=us-central1

# secrets
printf 'xxx' | gcloud secrets create wa-token --data-file=-
printf 'xxx' | gcloud secrets create wa-app-secret --data-file=-
printf 'xxx' | gcloud secrets create wa-verify-token --data-file=-
printf 'xxx' | gcloud secrets create anthropic-key --data-file=-
printf 'xxx' | gcloud secrets create smartsheet-token --data-file=-

# let Cloud Run's service account read secrets and use Firestore
PN=$(gcloud projects describe $(gcloud config get project) --format='value(projectNumber)')
SA="$PN-compute@developer.gserviceaccount.com"
gcloud projects add-iam-policy-binding $(gcloud config get project) \
  --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
gcloud projects add-iam-policy-binding $(gcloud config get project) \
  --member=serviceAccount:$SA --role=roles/datastore.user
# new projects: the same account also runs the build
gcloud projects add-iam-policy-binding $(gcloud config get project) \
  --member=serviceAccount:$SA --role=roles/run.builder
gcloud projects add-iam-policy-binding $(gcloud config get project) \
  --member=serviceAccount:$SA --role=roles/serviceusage.serviceUsageConsumer

gcloud run deploy parts-bot --source . --region us-central1 \
  --allow-unauthenticated --timeout 180 --max-instances 3 \
  --set-env-vars "^;^WA_PHONE_NUMBER_ID=XXXX;ALLOWED_NUMBERS=1970XXXXXXX,1970YYYYYYY" \
  --set-secrets WA_TOKEN=wa-token:latest,WA_APP_SECRET=wa-app-secret:latest,WA_VERIFY_TOKEN=wa-verify-token:latest,ANTHROPIC_API_KEY=anthropic-key:latest,SMARTSHEET_TOKEN=smartsheet-token:latest
```

The `^;^` makes `;` the separator between env vars, since ALLOWED_NUMBERS has commas in it.

`--allow-unauthenticated` is required because Meta has to reach the webhook. The signature check in `main.py` is what keeps everyone else out.

## Hook up Meta

1. In the Meta app, go to WhatsApp > Configuration > Webhook. Set the callback URL to `https://<cloud-run-url>/webhook` and enter your verify token.
2. Subscribe to the **messages** field.
3. Text the test number from a phone listed in `ALLOWED_NUMBERS`.

## Cleanup (optional)

Each message ID gets a small doc in the `wa_seen` collection for retry protection. Set a Firestore TTL policy on it, or ignore it; it's tiny.
