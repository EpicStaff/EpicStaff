/**
 * What an offline webhook trigger does to the calls of the Twilio channel on it: the voice URL and the stream refuse
 * them, whatever the trigger's provider, until the trigger is switched back on.
 */
export const TWILIO_OFFLINE_TRIGGER_NOTE =
    'This trigger is offline. Calls to the channel are refused until it is back online.';
