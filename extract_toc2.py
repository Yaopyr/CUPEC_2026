"""Extract Python bytecode from PyInstaller exe using binary search for marshal code objects."""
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

# The PYZ archive typically starts with 'PYZ-00.pyz' or similar markers
# Let's look for PyInstaller PYZ archive
pyz_marker = b'PYZ-00.pyz'
pyz_pos = data.find(pyz_marker)
print(f"PYZ marker at: {pyz_pos}")

# The actual PYZ data follows the CArchive TOC entries
# Let's try to find the PYZ using the file paths we found
# Look for b'app\main_window.py' in the data
target = b'app\\main_window.py'
target2 = b'app/main_window.py'
pos1 = data.find(target)
pos2 = data.find(target2)
print(f"app\\main_window.py at: {pos1}")
print(f"app/main_window.py at: {pos2}")

# If we have a PYZ, let's find it
# PYZ is a zlib-compressed archive
# Try to find PYZ-00
pyz_markers = [b'PYZ-00.pyz', b'PYZ-01.pyz', b'PYZ-00', b'PYZ\x00']
for marker in pyz_markers:
    pos = data.find(marker)
    if pos != -1:
        print(f"Found PYZ marker '{marker}' at {pos}")
        # The PYZ structure: marker at beginning of TOC entry name
        # Let's look around this position
        context = data[max(0,pos-20):pos+50]
        print(f"  Context: {context!r}")
        break

# Alternative: Look for zlib-compressed data blocks that start with specific patterns
# Python .pyc files start with a magic number (for 3.13 it's 0xA7 0x0D 0x0D 0x0A)
# But PyInstaller stores them without the header

# Let's try searching for marshal code objects
# Look for TYPE_CODE (0x63) in marshal
# But this is unreliable...

# Instead, let's try to find the PYZ by looking for zlib streams
# A valid zlib stream starts with certain bit patterns
# Common zlib header bytes: 0x78 0x01, 0x78 0x9C, 0x78 0xDA

# Let's look for the TOC more carefully
# After the main exe, there's the CArchive
# The CArchive ENDS the file, preceded by TOC, preceded by actual data
# Format:
# [actual embedded data blocks]
# [TOC entries - variable length]
# [package_length:4][toc_length:4][python_version:4][python_length:4][MAGIC:8]
# The package_length tells us where the CArchive data starts

# We already found the magic at offset 55270408
pos = 55270408
magic_len = 8  # MEI + 4 padding bytes
toc_start_from_end = pos + magic_len

if toc_start_from_end + 16 <= len(data):
    # These are from the end of the file looking forward
    pkg_len = struct.unpack('!I', data[toc_start_from_end:toc_start_from_end+4])[0]
    toc_len = struct.unpack('!I', data[toc_start_from_end+4:toc_start_from_end+8])[0]
    pyvers = struct.unpack('!I', data[toc_start_from_end+8:toc_start_from_end+12])[0]
    pylen = struct.unpack('!I', data[toc_start_from_end+12:toc_start_from_end+16])[0]
    
    print(f"\n=== CArchive Header ===")
    print(f"Package length: {pkg_len} (from file start)")
    print(f"TOC length: {toc_len}")
    print(f"Python version: {pyvers}")
    print(f"Python module length: {pylen}")
    
    # The actual TOC entries start right after this header
    toc_entry_start = toc_start_from_end + 16
    
    # But wait - the package length should equal the position where data starts
    # In PyInstaller, the package is at the BEGINNING of the exe (offset 0)
    # So pkg_len should point to the CArchive header position
    # That means: data_offset = pos - pkg_len?
    # Actually, the CArchive is appended to the bootloader. The bootloader starts at 0.
    # No, the package length is the length of the embedded data portion + TOC
    
    # Let me re-read the PyInstaller source structure:
    # The CArchive format (in-file):
    # [embedded_data...][TOC entries][header: pkg_len, toc_len, pyver, pylen, MAGIC]
    # TOC entries start at: pos - (toc_len * variable_entry_size)
    
    # Actually let me just try a simpler approach:
    # Parse TOC entries from the known position
    current = toc_entry_start
    entries = []
    
    for i in range(min(toc_len, 1000)):  # Limit to 1000 entries for safety
        if current + 13 > len(data):
            break
        esize = struct.unpack('!I', data[current:current+4])[0]
        epos = struct.unpack('!I', data[current+4:current+8])[0]
        cflag = struct.unpack('!I', data[current+8:current+12])[0]
        tc = chr(data[current+12])
        nend = data.find(b'\x00', current+13)
        if nend == -1:
            break
        name = data[current+13:nend].decode('utf-8', errors='replace')
        dend = data.find(b'\x00', nend+1)
        if dend == -1:
            dend = nend + 1
        entries.append({'name': name, 'pos': epos, 'size': esize, 'compressed': cflag, 'tc': tc, 'i': i})
        current = dend + 1
    
    print(f"\nParsed {len(entries)} TOC entries")
    
    # List all entries
    for e in entries:
        tc_desc = {'d': 'dep', 's': 'src', 'b': 'bin', 'z': 'pyz', 'm': 'mod', 'o': 'opt', 'x': 'ext'}
        desc = tc_desc.get(e['tc'], e['tc'])
        print(f"  [{desc}] {e['name']} (size={e['size']}, pos={e['pos']}, comp={e['compressed']})")
