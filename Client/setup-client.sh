#!/usr/bin/env bash
set -e

SERVER_URL="$1"
if [ -z "$SERVER_URL" ]; then
  echo "Verwendung: bash setup-client.sh http://<IP-VON-PC-1>:8080"
  exit 1
fi
SERVER_URL="${SERVER_URL%/}"

echo "==> 1. Benötigte Pakete installieren..."
sudo apt-get update
sudo apt-get install -y chromium unclutter python3-requests python3-websocket x11-xserver-utils

echo "==> 2. Chrome/Chromium-Richtlinien setzen (keine Updates, keine Popups)..."
sudo mkdir -p /etc/chromium/policies/managed /etc/opt/chrome/policies/managed
cat << 'EOF' | sudo tee /etc/chromium/policies/managed/infobildschirm.json /etc/opt/chrome/policies/managed/infobildschirm.json > /dev/null
{
  "ComponentUpdatesEnabled": false,
  "DefaultBrowserSettingEnabled": false,
  "TranslateEnabled": false,
  "PasswordManagerEnabled": false,
  "AutofillAddressEnabled": false,
  "AutofillCreditCardEnabled": false,
  "PromotionalTabsEnabled": false,
  "MetricsReportingEnabled": false,
  "BrowserSignin": 0,
  "SyncDisabled": true,
  "BackgroundModeEnabled": false,
  "HideWebStoreIcon": true,
  "SuppressUnsupportedOSWarning": true
}
EOF

echo "==> 3. Linux Mint Benachrichtigungen, Bildschirmschoner & Energiesparen abschalten..."
gsettings set org.cinnamon.desktop.notifications display-notifications false || true
gsettings set org.cinnamon.desktop.screensaver lock-enabled false || true
gsettings set org.cinnamon.desktop.session idle-delay 0 || true
gsettings set org.cinnamon.settings-daemon.plugins.power sleep-display-ac 0 || true
gsettings set org.cinnamon.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' || true

# Mint-Update-Manager & Willkommensbildschirm aus Autostart entfernen
mkdir -p "$HOME/.config/autostart"
for app in mintupdate mintwelcome; do
  cat << EOF > "$HOME/.config/autostart/${app}.desktop"
[Desktop Entry]
Type=Application
Name=${app}
Hidden=true
EOF
done

echo "==> 4. Kiosk-Player installieren..."
sudo mkdir -p /opt/infobildschirm
echo "$SERVER_URL" | sudo tee /opt/infobildschirm/server_url.txt > /dev/null

cat << 'EOF' | sudo tee /opt/infobildschirm/player.py > /dev/null
#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
import requests
import websocket

SERVER_URL = Path("/opt/infobildschirm/server_url.txt").read_text().strip().rstrip("/")
PROFILE_DIR = Path.home() / ".config" / "infobildschirm-chrome"
CDP_URL = "http://127.0.0.1:9222/json/list"

browser_proc = None


def find_browser():
    for name in ("chromium", "chromium-browser", "google-chrome"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError("Kein Chromium/Chrome gefunden!")


def mark_clean_exit():
    prefs = PROFILE_DIR / "Default" / "Preferences"
    if prefs.exists():
        try:
            text = prefs.read_text(encoding="utf-8")
            text = text.replace('"exited_cleanly":false', '"exited_cleanly":true')
            text = text.replace('"exit_type":"Crashed"', '"exit_type":"Normal"')
            prefs.write_text(text, encoding="utf-8")
        except Exception:
            pass


def start_browser():
    global browser_proc
    subprocess.run(["pkill", "-f", str(PROFILE_DIR)], stderr=subprocess.DEVNULL)
    time.sleep(1)
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    mark_clean_exit()

    cmd = [
        find_browser(),
        "--kiosk",
        "--noerrdialogs",
        "--disable-infobars",
        "--no-first-run",
        "--disable-session-crashed-bubble",
        "--disable-features=Translate,TranslateUI,InfiniteSessionRestore,MediaRouter",
        "--disable-component-update",
        "--check-for-update-interval=31536000",
        "--simulate-outdated-no-au=Tue, 31 Dec 2099 23:59:59 GMT",
        "--autoplay-policy=no-user-gesture-required",
        "--password-store=basic",
        "--remote-debugging-port=9222",
        "--remote-allow-origins=*",
        f"--user-data-dir={PROFILE_DIR}",
        f"{SERVER_URL}/view/empty",
    ]
    browser_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for _ in range(30):
        try:
            r = requests.get(CDP_URL, timeout=1)
            if r.ok and any(t.get("type") == "page" for t in r.json()):
                return
        except Exception:
            pass
        time.sleep(0.5)


def ensure_browser():
    try:
        r = requests.get(CDP_URL, timeout=2)
        if r.ok and any(t.get("type") == "page" for t in r.json()):
            return
    except Exception:
        pass
    start_browser()


def navigate(url):
    ensure_browser()
    targets = requests.get(CDP_URL, timeout=3).json()
    page = next(t for t in targets if t.get("type") == "page")
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], suppress_origin=True, timeout=5)
    try:
        ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
        ws.recv()
    finally:
        ws.close()


def fetch_playlist():
    r = requests.get(f"{SERVER_URL}/api/playlist", timeout=4)
    r.raise_for_status()
    return r.json()


def full_url(raw_url, item_type):
    if raw_url.startswith("/"):
        sep = "&" if "?" in raw_url else "?"
        if item_type == "intro":
            return f"{SERVER_URL}{raw_url}{sep}t={int(time.time())}"
        return f"{SERVER_URL}{raw_url}"
    return raw_url


def main():
    ensure_browser()
    last_data = {"version": -1, "items": []}
    current_url = ""

    while True:
        try:
            last_data = fetch_playlist()
        except Exception:
            pass

        items = last_data.get("items", [])
        version = last_data.get("version", -1)

        if not items:
            empty = f"{SERVER_URL}/view/empty"
            if current_url != empty:
                try:
                    navigate(empty)
                    current_url = empty
                except Exception:
                    pass
            time.sleep(3)
            continue

        restarted = False
        for item in items:
            target = full_url(item["url"], item["type"])
            # Falls nur eine einzige Webseite aktiv ist, nicht ständig neu laden
            if not (len(items) == 1 and item["type"] == "web" and current_url == target):
                try:
                    navigate(target)
                    current_url = target
                except Exception:
                    ensure_browser()

            # Warten + alle 2 Sek. prüfen, ob im Admin-Panel gespeichert wurde
            end_time = time.time() + max(1, int(item.get("duration", 10)))
            while time.time() < end_time:
                time.sleep(min(2, max(0.2, end_time - time.time())))
                try:
                    check = fetch_playlist()
                    if check.get("version") != version:
                        last_data = check
                        restarted = True
                        break
                except Exception:
                    pass
            if restarted:
                break


if __name__ == "__main__":
    main()
EOF
sudo chmod +x /opt/infobildschirm/player.py

cat << 'EOF' | sudo tee /opt/infobildschirm/start-kiosk.sh > /dev/null
#!/usr/bin/env bash
sleep 5
xset s off -dpms s noblank
unclutter -idle 1 -root &
exec /usr/bin/python3 /opt/infobildschirm/player.py
EOF
sudo chmod +x /opt/infobildschirm/start-kiosk.sh

echo "==> 5. Autostart einrichten..."
cat << 'EOF' > "$HOME/.config/autostart/infobildschirm.desktop"
[Desktop Entry]
Type=Application
Name=Infobildschirm Kiosk
Exec=/opt/infobildschirm/start-kiosk.sh
X-GNOME-Autostart-enabled=true
EOF

echo ""
echo "FERTIG! Du kannst den Kiosk sofort testen mit:"
echo "  /opt/infobildschirm/start-kiosk.sh"
echo "(Zum Beenden später: Alt+F4 oder im Terminal 'pkill -f player.py && pkill chromium')"