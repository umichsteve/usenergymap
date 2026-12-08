/* US Energy Map — newsletter double opt-in capture.
   Drives every [data-newsletter-form] block on the page: posts to the
   grand-roma-subscribe Worker, which mints a row in grand-roma-list and
   (when SENDS_ENABLED=true and the brand's Resend key is set) emails a
   confirm link. GA4 generate_lead fires on success; Ads conversion is left
   to lead-capture.js — a newsletter signup is not a paid-sample lead.
*/
(function () {
  var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  // The URL is attribute-overridable so a preview build can point at a
  // staging worker without editing JS. Default is production.
  var DEFAULT_ENDPOINT = "https://grand-roma-subscribe.grandromallc.workers.dev/subscribe";

  function init(block) {
    var form = block.querySelector("form");
    var input = block.querySelector('input[type="email"]');
    var button = block.querySelector("button");
    var msg = block.querySelector(".newsletter-msg");
    if (!form || !input || !button || !msg) return;

    var source = block.getAttribute("data-source") || location.pathname;
    var endpoint = block.getAttribute("data-endpoint") || DEFAULT_ENDPOINT;
    // When set, a successful subscribe also kicks off a file download. This is
    // what powers the /data and /data-centers "free Texas sample" offer: the
    // same weekly-changes opt-in, plus a direct link to the pre-built state CSV.
    var downloadUrl = block.getAttribute("data-success-download") || "";
    var downloadFilename = block.getAttribute("data-success-filename") || "";
    var downloadMsg = block.getAttribute("data-success-msg") || "";

    function say(text, cls) {
      msg.textContent = text;
      msg.className = "newsletter-msg" + (cls ? " " + cls : "");
    }

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var email = (input.value || "").trim();
      if (!EMAIL_RE.test(email)) {
        say("Enter a valid email address.", "err");
        input.focus();
        return;
      }
      button.disabled = true;
      say("Sending…");

      fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email, site: "usenergymap", source: source }),
      })
        .then(function (res) { return res.json().then(function (d) { return { ok: res.ok, d: d }; }); })
        .then(function (r) {
          if (!r.ok || !r.d.ok) {
            say((r.d && r.d.error) || "We couldn't sign you up just now. Try again in a moment.", "err");
            button.disabled = false;
            return;
          }
          if (downloadUrl) {
            // data-success-msg is the download line only. The confirm sentence is
            // added here, and only when the Worker reports a fresh subscribe —
            // a returning address has already confirmed, so the sentence would
            // be wrong for them.
            var line = downloadMsg || "Your Texas CSV is downloading.";
            var confirmLine = r.d.status === "already"
              ? ""
              : " Check your inbox to confirm the weekly email.";
            say(line + confirmLine, "ok");
          } else if (r.d.status === "already") {
            say("You're already on the list.", "ok");
          } else {
            say("Check your inbox to confirm your subscription.", "ok");
          }
          input.disabled = true;
          button.textContent = downloadUrl ? "Sent ✓" : "Signed up ✓";
          if (downloadUrl) {
            var a = document.createElement("a");
            a.href = downloadUrl;
            if (downloadFilename) a.download = downloadFilename;
            a.rel = "noopener";
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            // Pop-up blockers, assistive tech, and old iOS Safari sometimes
            // swallow the synthetic click. A visible fallback link under the
            // status message keeps the file reachable without re-subscribing.
            if (!block.querySelector(".newsletter-fallback")) {
              var p = document.createElement("p");
              p.className = "newsletter-fallback";
              var link = document.createElement("a");
              link.href = downloadUrl;
              if (downloadFilename) link.download = downloadFilename;
              link.rel = "noopener";
              link.textContent = "Get the CSV";
              p.appendChild(document.createTextNode("Download didn't start? "));
              p.appendChild(link);
              msg.parentNode.insertBefore(p, msg.nextSibling);
            }
          }
          if (typeof window.gtag === "function") {
            window.gtag("event", "generate_lead", {
              source: source,
              method: downloadUrl ? "sample-subscribe" : "newsletter",
            });
          }
        })
        .catch(function () {
          say("We couldn't reach the server. Try again in a moment.", "err");
          button.disabled = false;
        });
    });
  }

  function boot() {
    var blocks = document.querySelectorAll("[data-newsletter-form]");
    for (var i = 0; i < blocks.length; i++) init(blocks[i]);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
