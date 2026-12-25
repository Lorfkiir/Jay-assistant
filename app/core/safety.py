"""Общие списки безопасности."""
from pathlib import Path

# Типы файлов, которые Джей не открывает и не отправляет в чат ссылкой: программы, скрипты, ярлыки, образы и макросы.
RISKY = frozenset({".py", ".pyw", ".url", ".chm", ".docm", ".xlsm", ".pptm", ".wsh", ".inf", ".application", ".appref-ms", ".settingcontent-ms", ".psm1", ".iso", ".vhd", ".vhdx", ".pif", ".gadget", ".cpl", ".msc", ".msp", ".ws", ".sct", ".dll", ".sys", ".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".lnk", ".reg", ".hta",
         ".jar", ".appx", ".msix"})


def is_risky(path) -> bool:
    return Path(str(path)).suffix.lower() in RISKY
