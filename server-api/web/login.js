// Login page: sends the password once; the server answers with a cookie this script can't read.
document.getElementById("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const pw = document.getElementById("pw"), err = document.getElementById("err"), btn = ev.target.querySelector("button");
  btn.disabled = true;
  err.textContent = "";
  try {
    const r = await fetch("/api/signin", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Dashboard": "1" }, body: JSON.stringify({ password: pw.value }) });
    if (r.ok) {
      // "/" keeps the #page that was asked for; a plain reload would stay on /login
      location.replace("/" + (location.hash || "#home"));
      if (location.pathname === "/") location.reload();
      return;
    }
    err.textContent = (await r.json().catch(() => ({}))).error || "That didn't work. Try again.";
  } catch (e) {
    err.textContent = "Can't reach the server.";
  }
  btn.disabled = false;
  pw.select();
});
