@echo off
echo Launching dedicated Google Chrome profile...
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --user-data-dir="%~dp0chrome_debug_profile" "https://www.amazon.com"
echo.
echo =========================================================================
echo ACTION REQUIRED:
echo 1. In the Chrome window that just opened, log in to Amazon Business.
echo 2. Set the delivery location to Zip Code 77713 (Beaumont, TX).
echo 3. Once done, close the Chrome browser window.
echo =========================================================================
echo.
pause
