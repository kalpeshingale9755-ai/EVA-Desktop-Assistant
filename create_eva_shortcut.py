"""Creates an "EVA" icon on your Windows Desktop. Double-click it and EVA starts.

Run it ONCE, from the EVA folder, with the same Python you use to run EVA
(activate your virtual environment first if you use one):

    python create_eva_shortcut.py

Options:
    --debug    make the icon open a console window too, so you can see errors
               (it is called "EVA (debug)" and sits next to the normal one)

The icon remembers which Python and which folder it was made with.
If you move the EVA folder or change Python, run this script again.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ICON = ROOT / "assets" / "eva.ico"


def ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def main() -> None:
    if sys.platform != "win32":
        sys.exit("This script is for Windows only.")

    debug = "--debug" in sys.argv
    entry = ROOT / "main.py"
    if not entry.exists():
        sys.exit(f"Could not find {entry}. Run this script from inside the EVA folder (the one that has main.py).")

    python = Path(sys.executable)
    if not debug:
        windowless = python.with_name("pythonw.exe")
        if windowless.exists():
            python = windowless
    name = "EVA (debug)" if debug else "EVA"

    script = (
        "$desktop=[Environment]::GetFolderPath('Desktop');"
        f"$link=Join-Path $desktop {ps_quote(name + '.lnk')};"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($link);"
        f"$s.TargetPath={ps_quote(python)};"
        f"$s.Arguments={ps_quote(chr(34) + str(entry) + chr(34))};"
        f"$s.WorkingDirectory={ps_quote(ROOT)};"
        f"$s.IconLocation={ps_quote(str(ICON) + ',0')};"
        "$s.Description='Start EVA';"
        "$s.Save();"
        "Write-Output $link"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.exit("Could not create the shortcut:\n" + result.stderr)
    print("Shortcut created:", result.stdout.strip())
    print("Uses Python:", python)
    print("Starts      :", entry)


if __name__ == "__main__":
    main()
