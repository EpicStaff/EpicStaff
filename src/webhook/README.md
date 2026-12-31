# How to Run

## Step 1: Start Redis
The service requires a running Redis server. 

## Step 2: Run the Service
`python run.py`
to load variables from system environment 
OR
`python run.py --debug`
to load variables from the `src/.debug.env` file

## Testing
### Send a Test Webhook
curl -X POST "<WEBHOOK_PUBLIC_BASE_URL>/webhooks/<trigger public_id>/<trigger path>" -H "Content-Type: application/json" -H "EPICSTAFF_API_KEY: <trigger secret>" -d "{\"event\": \"test\"}"

The trigger's `live_url` in the API is this URL. See `docs/webhook/Webhook_Developer_Guide.md`.