// Kept as a retired endpoint so an existing deployment can be safely
// redeployed and no longer send contact-form email.
Deno.serve(() => new Response(
  JSON.stringify({ error: "Contact form submissions are disabled. Please use WhatsApp." }),
  {
    status: 410,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    },
  },
));
