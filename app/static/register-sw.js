if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js?v=20261226-10", { updateViaCache: "none" })
      .then(registration => registration.update())
      .catch(() => {});
  });
}
