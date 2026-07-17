import subprocess
import os
import sys

def launch_chrome():
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Local\Google\Chrome\Application\chrome.exe"
    ]
    
    selected_path = None
    for path in chrome_paths:
        if os.path.exists(path):
            selected_path = path
            break
            
    if not selected_path:
        print("ERROR: Could not find Google Chrome installation path.")
        sys.exit(1)

    user_data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chrome_debug_profile")
    cmd = [
        selected_path,
        "--remote-debugging-port=9222",
        f"--user-data-dir={user_data_dir}",
        "--profile-directory=Default",
        "https://www.amazon.com/dp/B00R8KOTLQ"
    ]

    print(f"Launching Chrome with: {selected_path}")
    print("Command details: " + " ".join(cmd))
    subprocess.Popen(cmd)
    print("\nSUCCESS: Chrome has been launched with remote debugging enabled!")
    print("Please check your screen. A Google Chrome window should have opened.")
    print("Keep that window open and run the bot now.")

if __name__ == "__main__":
    launch_chrome()
