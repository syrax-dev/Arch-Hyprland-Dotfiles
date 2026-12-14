(async function islandLyrics() {
    const spotify = globalThis.Spicetify;
    if (!spotify?.Player?.data || !spotify.CosmosAsync) {
        setTimeout(islandLyrics, 1000);
        return;
    }

    let trackId;
    let lines;
    let active = false;
    let publishedAt = 0;

    async function update() {
        const uri = spotify.Player.data?.item?.uri;
        const id = uri?.match(/^spotify:track:([A-Za-z0-9]{22})$/)?.[1];
        if (!id || active) return;
        active = true;
        try {
            if (id !== trackId) {
                trackId = id;
                lines = null;
                const url = `https://spclient.wg.spotify.com/color-lyrics/v2/track/${id}?format=json&vocalRemoval=false&market=from_token`;
                const { lyrics } = await spotify.CosmosAsync.get(url);
                if (lyrics?.syncType === "LINE_SYNCED") {
                    lines = lyrics.lines.map(line => [Number(line.startTimeMs), line.words]);
                    publishedAt = 0;
                }
            }
            if (lines?.length && Date.now() - publishedAt > 8000) {
                const response = await fetch("http://127.0.0.1:41739/lyrics", {
                    method: "POST",
                    body: JSON.stringify({ id, lines }),
                });
                if (response.ok) publishedAt = Date.now();
            }
        } catch {
            // The Island can be stopped independently of Spotify.
        } finally {
            active = false;
        }
    }

    spotify.Player.addEventListener("songchange", update);
    setInterval(update, 3000);
    update();
})();

(function islandDesktopPalette() {
    const cacheKey = "island-desktop-palette";
    const style = document.createElement("style");
    style.id = cacheKey;
    style.textContent = localStorage.getItem(cacheKey) || "";
    const transitionStyle = document.createElement("style");
    transitionStyle.id = `${cacheKey}-transition`;
    transitionStyle.textContent = `
html.island-theme-animating *,
html.island-theme-animating *::before,
html.island-theme-animating *::after {
  transition-property: background-color, color, border-color, fill, stroke, box-shadow !important;
  transition-duration: 500ms !important;
  transition-timing-function: cubic-bezier(0.22, 1, 0.36, 1) !important;
}`;
    document.head.append(transitionStyle, style);

    let revision = null;
    let initialized = false;
    let animTimer = 0;

    function applyPaletteCss(css) {
        if (css === style.textContent) return;
        if (initialized) {
            const root = document.documentElement;
            root.classList.add("island-theme-animating");
            void root.offsetWidth;
            style.textContent = css;
            clearTimeout(animTimer);
            animTimer = setTimeout(() => root.classList.remove("island-theme-animating"), 550);
        } else {
            style.textContent = css;
        }
        localStorage.setItem(cacheKey, css);
    }

    async function syncPalette() {
        let nextDelay = 1500;
        try {
            const query = revision !== null ? `?since=${encodeURIComponent(revision)}` : "";
            const response = await fetch(`http://127.0.0.1:41739/theme.css${query}`, {
                cache: "no-store",
                signal: AbortSignal.timeout(2500),
            });
            const revHeader = response.headers.get("X-Theme-Revision");
            if (revHeader !== null) {
                revision = revHeader;
                nextDelay = 20;
            }
            if (response.status === 200) {
                const css = await response.text();
                applyPaletteCss(css);
                initialized = true;
            } else if (response.status === 204) {
                initialized = true;
            }
        } catch {
            revision = null;
            // Keep the last palette while the Island is restarting.
        } finally {
            setTimeout(syncPalette, nextDelay);
        }
    }

    syncPalette();
})();
