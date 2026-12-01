// Same-origin API client. Authentication stays in a server-managed HttpOnly
// cookie; browser code never stores the password.
export async function api(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  let body = options.body;
  if (body != null && !(body instanceof FormData) && typeof body !== "string") {
    headers.set("content-type", "application/json");
    body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: method === "GET" || method === "HEAD" ? undefined : body,
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
  } catch (cause) {
    const error = new Error("Could not reach the store service. Check the connection and try again.");
    error.cause = cause;
    error.status = 503;
    throw error;
  }
  const text = await response.text();
  let data = null;
  if (text) {
    try { data = JSON.parse(text); }
    catch { data = { error: "The store service returned an unreadable response." }; }
  }
  if (!response.ok) {
    const error = new Error(data?.error || data?.message || `The request failed (${response.status}).`);
    error.status = response.status;
    error.code = data?.code;
    throw error;
  }
  return data;
}
