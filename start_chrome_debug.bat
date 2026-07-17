@echo off
echo Launching the dedicated Chrome profile in remote debugging mode (port 9222)...
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%~dp0chrome_debug_profile" --profile-directory="Default" "https://www.amazon.com/dp/B00R8KOTLQ"

echo Chrome has been launched successfully! Keep the browser window open.
pause
