"""Создаёт version_info.txt (свойства exe: версия, название) из screen_translator/VERSION."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
v = (ROOT / "screen_translator" / "VERSION").read_text("utf-8").strip()
nums = [int(x) for x in v.split(".")[:3]] + [0]
while len(nums) < 4:
    nums.insert(-1, 0)
t = tuple(nums[:4])
(ROOT / "packaging" / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
  kids=[
    StringFileInfo([StringTable('041904B0', [
      StringStruct('CompanyName', 'CrazyDex'),
      StringStruct('FileDescription', 'Экранный переводчик'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'ScreenTranslator'),
      StringStruct('OriginalFilename', 'ScreenTranslator.exe'),
      StringStruct('ProductName', 'Экранный переводчик'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [0x0419, 1200])])
  ]
)
""", "utf-8")
print(v)
