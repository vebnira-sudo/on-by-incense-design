const $ = (id) => document.getElementById(id);
const form = $("setup-form");
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("setup-submit");
  const password = $("setup-password").value;
  if (password.length < 12 || !/[a-z]/.test(password) || !/[A-Z]/.test(password) || !/\d/.test(password) || !/[^A-Za-z\d]/.test(password)) {
    $("setup-error").textContent = "Use 12+ characters with upper and lower case, a number, and a symbol.";
    return;
  }
  if (password !== $("setup-confirm").value) {
    $("setup-error").textContent = "The passwords do not match.";
    return;
  }
  button.disabled = true;
  $("setup-error").textContent = "Setting up Admin…";
  try {
    const response = await fetch("/api/admin/setup", {
      method: "POST",
      headers: { "content-type": "application/json", "x-bootstrap-secret": $("setup-key").value },
      credentials: "same-origin",
      cache: "no-store",
      body: JSON.stringify({ password }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Admin setup could not be completed.");
    $("setup-key").value = "";
    $("setup-password").value = "";
    $("setup-confirm").value = "";
    form.classList.add("hidden");
    $("setup-error").textContent = "";
    $("recovery-code-result").textContent = result.recovery_code;
    $("recovery-result").classList.remove("hidden");
  } catch (error) {
    $("setup-error").textContent = error.message || "Could not reach the store service. Try again.";
    button.disabled = false;
  }
});

$("copy-recovery-code").addEventListener("click", async () => {
  const button = $("copy-recovery-code");
  try {
    await navigator.clipboard.writeText($("recovery-code-result").textContent);
    button.textContent = "Copied — save it in the password manager";
  } catch {
    button.textContent = "Select the code above and copy it";
  }
});
