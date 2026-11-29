import { api } from "./api.js";

const form = document.getElementById("setup-form");
const error = document.getElementById("setup-error");
const result = document.getElementById("setup-result");
const button = document.getElementById("setup-submit");

try {
  const status = await api("/api/admin/status");
  if (status.initialized) {
    form.hidden = true;
    result.textContent = "Admin setup is already complete. Return to the admin login page.";
  }
} catch (failure) {
  error.textContent = failure.message || "Could not check admin setup status. Refresh this page and try again.";
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  error.textContent = "";
  const password = document.getElementById("setup-password").value;
  if (password !== document.getElementById("setup-confirm").value) {
    error.textContent = "The passwords do not match.";
    return;
  }
  const masterPassword = document.getElementById("setup-master-password").value;
  if (masterPassword !== document.getElementById("setup-master-confirm").value) {
    error.textContent = "The master recovery passwords do not match.";
    return;
  }
  if (password === masterPassword) {
    error.textContent = "Choose different Admin and master recovery passwords.";
    return;
  }
  button.disabled = true;
  button.textContent = "Setting up…";
  try {
    const setupResult = await api("/api/admin/setup", { method: "POST", body: { setup_code: document.getElementById("setup-code").value.trim(), password, master_password: masterPassword } });
    form.reset();
    result.textContent = `${setupResult.message}\n\nYour one-time backup code: ${setupResult.recovery_code}\n\nYour master recovery password can be used more than once. Store it somewhere private.`;
    result.classList.add("recovery-code-result");
    button.textContent = "Setup complete";
  } catch (failure) {
    if (failure.status === 403) {
      error.textContent = failure.message || "Setup code rejected. Check the configured one-time setup code with your service administrator.";
    } else if (failure.status === 409) {
      error.textContent = "Admin setup has already been completed. Return to the admin login page.";
      form.hidden = true;
      result.textContent = error.textContent;
    } else {
      error.textContent = failure.message || "Admin setup could not be completed. Check the fields and try again.";
    }
    button.disabled = false;
    button.textContent = "Create admin password";
  }
});
