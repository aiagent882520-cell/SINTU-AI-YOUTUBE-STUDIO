if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js?v=20261226-14", { updateViaCache: "none" })
      .then(registration => registration.update())
      .catch(() => {});
  });
}
