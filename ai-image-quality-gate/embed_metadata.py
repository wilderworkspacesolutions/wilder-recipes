"""Save an image as JPEG with an embedded sRGB ICC profile and XMP title, description and keywords, marked with the
IPTC DigitalSourceType "trainedAlgorithmicMedia" (the standard flag for fully AI-generated images).

    python embed_metadata.py in.png out.jpg --title "Red apple on a wooden table" --keywords apple,fruit,food
    python embed_metadata.py in.png out.jpg --title "..." --keywords-file kw.txt [--quality 100] [--max-mb 45]

Many stock agencies and asset managers read dc:title and dc:subject from XMP to prefill their upload forms.
"""
import argparse
import pathlib
import sys

from PIL import Image, ImageCms

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _xml(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def xmp(title, keywords, ai_generated=True):
    """Build an XMP packet with dc:title, dc:description, photoshop:Headline, dc:subject and (optionally) the IPTC
    DigitalSourceType for AI-generated media."""
    bag = "".join("<rdf:li>%s</rdf:li>" % _xml(k) for k in keywords)
    dst = ('<Iptc4xmpExt:DigitalSourceType>http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia'
           '</Iptc4xmpExt:DigitalSourceType>') if ai_generated else ""
    return ('<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
            'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">'
            '<dc:title><rdf:Alt><rdf:li xml:lang="x-default">%s</rdf:li></rdf:Alt></dc:title>'
            '<dc:description><rdf:Alt><rdf:li xml:lang="x-default">%s</rdf:li></rdf:Alt></dc:description>'
            '<photoshop:Headline>%s</photoshop:Headline>'
            '<dc:subject><rdf:Bag>%s</rdf:Bag></dc:subject>'
            '%s'
            '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
            ) % (_xml(title), _xml(title), _xml(title), bag, dst)


def save_jpeg(im, path, title, keywords, quality=100, max_mb=None, ai_generated=True):
    """Save as JPEG (4:4:4, sRGB ICC, XMP). If the file is over max_mb, save again at quality 95."""
    path = pathlib.Path(path)
    packet = xmp(title, keywords, ai_generated).encode("utf-8")
    im = im.convert("RGB")
    im.save(path, "JPEG", quality=quality, subsampling=0, optimize=True, icc_profile=SRGB, xmp=packet)
    if max_mb and path.stat().st_size > max_mb * 1024 * 1024:
        im.save(path, "JPEG", quality=95, subsampling=0, icc_profile=SRGB, xmp=packet)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Embed XMP title/keywords, sRGB ICC and the AI-generated flag.")
    ap.add_argument("src")
    ap.add_argument("dst", help="output .jpg")
    ap.add_argument("--title", required=True)
    ap.add_argument("--keywords", default="", help="comma separated")
    ap.add_argument("--keywords-file", help="one keyword per line (or comma separated)")
    ap.add_argument("--quality", type=int, default=100)
    ap.add_argument("--max-mb", type=float, help="re-save at quality 95 if larger than this")
    ap.add_argument("--not-ai", action="store_true", help="omit the trainedAlgorithmicMedia DigitalSourceType")
    a = ap.parse_args(argv)
    raw = a.keywords
    if a.keywords_file:
        raw += "," + pathlib.Path(a.keywords_file).read_text(encoding="utf-8").replace("\n", ",")
    kws, seen = [], set()
    for k in (x.strip() for x in raw.split(",")):
        if k and k.lower() not in seen:
            seen.add(k.lower())
            kws.append(k)
    with Image.open(a.src) as im:
        out = save_jpeg(im, a.dst, a.title, kws, a.quality, a.max_mb, not a.not_ai)
    print("wrote %s (%d keywords)" % (out, len(kws)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
