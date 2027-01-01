/* The sign-in page of the server, and the page that creates the account. */
const $ = id => document.getElementById(id), fresh = $("door").dataset.new === "yes";
$("about").textContent = fresh ? "Create your account. The setup code was shown on the server when you installed Skymoney. Choose a password of at least 12 characters." : "Sign in to your server.";
$("go").textContent = fresh ? "Create account" : "Sign in";
$("password").autocomplete = fresh ? "new-password" : "current-password";
$("code-row").hidden = $("again-row").hidden = !fresh;
(fresh ? $("code") : $("user")).focus();
$("door").addEventListener("submit", async e => {
  e.preventDefault(); const say = text => { $("said").textContent = text; };
  if (fresh && $("password").value !== $("again").value) return say("The two passwords are not the same");
  $("go").disabled = true; say("");
  try {
    const r = await fetch(fresh ? "/setup" : "/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: $("code").value, user: $("user").value, password: $("password").value }) }), d = await r.json();
    if (d.ok) return location.reload();
    say(d.error);
  } catch { say("The server did not answer. Is it on, and is Tailscale connected?"); }
  $("go").disabled = false;
});
