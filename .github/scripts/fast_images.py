"""由 image/ 的原圖產生 fast/160、fast/1200、fast/1800 的 WebP，並更新 fast/manifest.json。

- manifest 記錄每張原圖的 git 內容編號；編號沒變就不重做，同檔名換圖會自動重做。
- 原圖刪除時，對應的快速圖也會刪除。不會修改 image/ 裡的任何檔案。
- 只縮小不放大；會套用拍照方向、轉成 sRGB，輸出檔不含拍攝資訊（例如定位）。
"""
import io
import json
import os
import subprocess
import sys

from PIL import Image, ImageCms, ImageOps

EXTS = (".png", ".jpg", ".jpeg", ".webp")
# 尺寸: (品質, 以短邊或長邊計算)
SIZES = {160: (80, min), 1200: (86, min), 1800: (90, max)}
MANIFEST = "fast/manifest.json"


def originals():
    out = subprocess.run(
        ["git", "ls-tree", "-z", "HEAD", "image/"], check=True, capture_output=True
    ).stdout
    found = {}
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, sha = meta.decode().split()
        name = path.decode("utf-8")[len("image/"):]
        # 只處理一般檔案（略過子資料夾與連結）
        if kind == "blob" and mode in ("100644", "100755") and name.lower().endswith(EXTS):
            found[name] = sha[:12]
    return found


def load(path):
    with Image.open(path) as src:
        icc = src.info.get("icc_profile")
        im = ImageOps.exif_transpose(src)
        im.load()
    alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
    if im.mode not in ("RGB", "RGBA", "CMYK"):
        im = im.convert("RGBA" if alpha else "RGB")
    if icc:
        try:
            im = ImageCms.profileToProfile(
                im,
                ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                ImageCms.createProfile("sRGB"),
                outputMode="RGBA" if im.mode == "RGBA" else "RGB",
            )
        except (ImageCms.PyCMSError, OSError) as err:
            print(f"::warning::色彩設定無法轉換，改用原色：{err}")
    return im if im.mode in ("RGB", "RGBA") else im.convert("RGB")


def build(name):
    im = load(os.path.join("image", name))
    made = {}
    for size, (quality, side) in SIZES.items():
        k = min(1, size / side(im.size))
        wh = tuple(max(1, round(v * k)) for v in im.size)
        small = im if wh == im.size else im.resize(wh, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        small.save(buf, "WEBP", quality=quality, method=6, icc_profile=None, exif=b"", xmp=b"")
        made[size] = buf.getvalue()
    # 三種尺寸都成功才寫檔
    for size, data in made.items():
        with open(f"fast/{size}/{name}.webp", "wb") as f:
            f.write(data)


def remove(name):
    for size in SIZES:
        try:
            os.remove(f"fast/{size}/{name}.webp")
        except FileNotFoundError:
            pass


def main():
    for size in SIZES:
        os.makedirs(f"fast/{size}", exist_ok=True)
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            old = json.load(f)
    except FileNotFoundError:
        old = {}
    new, failed, built = {}, 0, 0
    for name, sha in originals().items():
        ready = all(os.path.exists(f"fast/{s}/{name}.webp") for s in SIZES)
        if old.get(name) == sha and ready:
            new[name] = sha
            continue
        try:
            build(name)
            new[name] = sha
            built += 1
        except Exception as err:  # 單張壞圖不影響其他圖，網站會改用原圖
            failed += 1
            remove(name)
            print(f"::error::處理失敗 {json.dumps(name)}: {type(err).__name__}")
    gone = [n for n in old if n not in new and "/" not in n and "\\" not in n]
    for name in gone:
        remove(name)
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:
        json.dump(new, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write("\n")
    print(f"total {len(new)}, built {built}, removed {len(gone)}, failed {failed}")
    if failed:
        # 讓工作流程先上傳成功的部分，最後再顯示失敗
        with open(os.environ.get("GITHUB_ENV", os.devnull), "a", encoding="utf-8") as f:
            f.write("FAST_FAILED=1\n")


if __name__ == "__main__":
    sys.exit(main())
