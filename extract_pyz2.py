"""Extract Python bytecode directly from PyInstaller PYZ."""
import struct
import zlib
import os
import marshal
import dis

EXE_PATH = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller.exe"
OUT_DIR = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller_extracted"

os.makedirs(OUT_DIR, exist_ok=True)

with open(EXE_PATH, "rb") as f:
    data = f.read()

file_size = len(data)
print(f"File size: {file_size} bytes ({file_size/1024/1024:.1f} MB)")

# The CArchive is appended at the end of the bootloader.
# Let's find it properly.

# PyInstaller 6.x CArchive header format at END of file:
# [MAGIC: 8 bytes] MEI + 4 more bytes + 0x0B
# Actually let me look at the very end of the file
print(f"\nLast 50 bytes: {data[-50:].hex(' ')}")
print(f"Last 50 bytes ASCII: {data[-50:]}")

# Let me look for the actual CArchive structure
# In PyInstaller, the CArchive is a PKG (package) within the executable
# The format is: data blocks + TOC + header
# 
# Let me search for the CArchive PKG header from the end of file backwards

# Looking at the data we already found:
# Magic at 55270408: b'MEI\x0c\x0b\n\x0b\x0e' 
# This is: M E I 0x0C 0x0B 0x0A 0x0B 0x0E

# Let me get the bytes around the magic to understand the format
magic_pos = data.rfind(b'MEI')
print(f"\nLast MEI at: {magic_pos}")

if magic_pos > 0:
    # Read the 8-byte magic
    magic = data[magic_pos:magic_pos+8]
    print(f"Magic: {magic!r} ({magic.hex(' ')})")
    
    # The header comes AFTER the magic (reading forward from end)
    # [package_length:8][toc_length:8]
    # Actually, in newer PyInstaller, the header might use 8-byte integers
    
    # Try 8-byte big-endian integers
    pkg_len8 = struct.unpack('!Q', data[magic_pos+8:magic_pos+16])[0]
    toc_len8 = struct.unpack('!Q', data[magic_pos+16:magic_pos+24])[0]
    print(f"8-byte: pkg_len={pkg_len8}, toc_len={toc_len8}")
    
    # Try 4-byte
    pkg_len4 = struct.unpack('!I', data[magic_pos+8:magic_pos+12])[0]
    toc_len4 = struct.unpack('!I', data[magic_pos+12:magic_pos+16])[0]
    print(f"4-byte: pkg_len={pkg_len4}, toc_len={toc_len4}")
    
    # The TOC entries end just before the header
    # The header starts at magic_pos-16 (4+4+4+4 = 16 bytes before magic)
    # Actually in CArchive the format is:
    # [embedded data]
    # [TOC entries - variable]
    # [headercookie_format:4][toc_length:4][python_version:4][python_length:4][MAGIC:8]
    # 
    # Wait, I think I had the order wrong. Let me re-read:
    # CArchive header is at the VERY END of the file:
    # ...TOC entries...[cookie_format:4][toc_length:4][python_version:4][python_length:4][MAGIC]
    
    # Let me try different interpretations
    # The TOC could be before the header
    # Let's look at what's before magic_pos
    py_len4 = struct.unpack('!I', data[magic_pos-4:magic_pos])[0]
    py_ver4 = struct.unpack('!I', data[magic_pos-8:magic_pos-4])[0]
    toc_cnt4 = struct.unpack('!I', data[magic_pos-12:magic_pos-8])[0]
    cookie4 = struct.unpack('!I', data[magic_pos-16:magic_pos-12])[0]
    print(f"\nBefore magic (4-byte ints):")
    print(f"  cookie={cookie4}, toc_count={toc_cnt4}, python_version={py_ver4}, python_length={py_len4}")
    
    # Try with different offsets
    for off in [12, 16, 20, 24]:
        toc_start = magic_pos - off
        vals = []
        for i in range(0, off, 4):
            if toc_start + i + 4 <= len(data):
                v = struct.unpack('!I', data[toc_start+i:toc_start+i+4])[0]
                vals.append(v)
        print(f"  offset={off}: {vals}")
    
    # Let's find where the TOC entries are
    # TOC entries are null-terminated strings preceded by metadata
    # Look for the pattern: [4 bytes][4 bytes][4 bytes][1 byte]['a']['p']['p']
    # where 'app' starts a TOC entry name
    
    # Search for b'app' with a new TOC header before it
    target = b'app\\main_window.py'
    pos = data.find(target)
    print(f"\nTarget string found at: {pos}")
    
    # Look at bytes around this position
    print(f"Bytes around TOC entry (pos {pos}):")
    for i in range(max(0, pos-20), min(len(data), pos+len(target)+5)):
        if i == pos:
            print(f"\n  --- NAME START ---")
        b = data[i]
        print(f"  [{i:10d}] {b:02x} {chr(b) if 32 <= b < 127 else '.'}", end="")
        if i == pos + len(target) - 1:
            print(f" <-- NAME END", end="")
        print()
    
    # Now let's search backwards from pos to find the entry header
    # The TOC entry format before the name string might be different
    # Let me look for the actual binary data of the Python source files
    
    # Let me find specific .pyc content by its marshal signature
    # Python 3.13 .pyc magic: \xF3\x0D\x0D\x0A (at PYZ pos 48590542)
    # Actually in PYZ, the entries don't have .pyc headers
    
    # Let me try to extract from the PYZ position directly
    pyz_pos = data.find(b'PYZ\x00')
    if pyz_pos > 0:
        print(f"\n=== PYZ directly at {pyz_pos} ===")
        # The PYZ data starts after the header
        # PYZ format: MAGIC(4 bytes) + TOC + zlib_data
        # MAGIC is: \xF3\x0D\x0D\x0A for 3.13
        
        pyz_header_start = pyz_pos + 4  # Skip 'PYZ\x00'
        # Actually the format is: PYZ\x00 + pyc_header(4 bytes) + PYZ TOC + zlib_data
        # Let me look at the bytes
        print(f"After PYZ\\x00: {data[pyz_header_start:pyz_header_start+20].hex(' ')}")
        
        # Try reading PYZ TOC
        # PYZ TOC contains entries with filename hashes and positions
        # This is complex. Let me try a simpler approach.
        
        # The PYZ data might actually be zlib-compressed from a certain point
        # A zlib header is typically 0x78 0x9C or 0x78 0xDA or 0x78 0x01
        
        # Let's search for zlib header near the PYZ position
        for search_off in range(pyz_header_start, min(pyz_header_start + 10000, file_size)):
            if data[search_off] == 0x78:
                # Check if next byte is valid zlib compression method
                if data[search_off+1] in (0x01, 0x5E, 0x9C, 0xDA):
                    print(f"\nPossible zlib start at {search_off}")
                    # Try to decompress
                    for end_try in range(min(search_off + 20000000, file_size), search_off, -1000000):
                        try:
                            decompressed = zlib.decompress(data[search_off:end_try])
                            print(f"  Decompressed successfully! Size: {len(decompressed)} bytes (end={end_try})")
                            # Check if this looks like a PYZ (contains marshal code)
                            if len(decompressed) > 100:
                                print(f"  First 100 bytes: {decompressed[:100]}")
                            break
                        except:
                            continue
                    break

print("\nDone.")
