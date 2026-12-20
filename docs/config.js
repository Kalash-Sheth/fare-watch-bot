// Dashboard connection settings. Both values are safe to publish:
// the publishable key can only call the two read-only dashboard functions in schema.sql.
// Supabase -> Project Settings -> API Keys: copy the Project URL and the "Publishable key" (sb_publishable_...).
// NEVER put the secret key (sb_secret_...) here.
window.FARE_WATCH_CONFIG = {
  supabaseUrl: "https://lddodfpgifvbwogngrts.supabase.co",      // e.g. "https://abcdefghijklm.supabase.co"
  publishableKey: "sb_publishable_eNAMmd3M3LZcQWlFkr2r8A_xkM5pbKL",   // e.g. "sb_publishable_xxxxxxxxxxxx"
  ownerName: "Vinay",
  travellers: 2,        // must match ADULTS in the bot (prices are totals for this many people)
  tripDays: "20",       // must match the bot's trip length (return this many days after leaving)
};
