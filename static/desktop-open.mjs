const grant = window.location.hash.slice(1);
history.replaceState(null, "", window.location.pathname);

async function launch() {
  if (grant) {
    const response = await fetch("/api/auth/desktop-grant", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({grant}),
    });
    if (!response.ok) throw new Error("desktop grant rejected");
  } else {
    const response = await fetch("/api/ledger/session", {cache: "no-store"});
    if (!response.ok || !(await response.json()).data?.user) throw new Error("missing desktop session");
  }
  window.location.replace("/ledger.html");
}

launch().catch(() => {
  document.querySelector("#launch-status").textContent = "请返回 Windows 桌面窗口，点击「打开账号台账」。";
});
