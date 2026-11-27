/**
 * Delivery state of the selected webhook trigger, derived from its provider and `live_url`, not from Telegram.
 * Only an ngrok trigger has a tunnel; any other is reached on the server's own address, so its state is its URL.
 */
export enum WebhookStatus {
    TUNNEL_CONNECTED = 'tunnel-connected',
    TUNNEL_NOT_CONNECTED = 'tunnel-not-connected',
    URL_READY = 'url-ready',
    URL_UNAVAILABLE = 'url-unavailable',
}
