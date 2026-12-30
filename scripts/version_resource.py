"""Windows executable metadata consumed by PyInstaller during Actions packaging."""
import re


def version_resource(version):
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('Invalid version')
    numbers = tuple(map(int, version.split('.'))) + (0,)
    return f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers!r}, prodvers={numbers!r}, mask=0x3f,
                    flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040904B0',[
    StringStruct('CompanyName','MaRuey'),
    StringStruct('FileDescription','RenderStride'),
    StringStruct('FileVersion',{version!r}),
    StringStruct('InternalName','RenderStride'),
    StringStruct('OriginalFilename','RenderStride.exe'),
    StringStruct('ProductName','RenderStride'),
    StringStruct('ProductVersion',{version!r})])]),
    VarFileInfo([VarStruct('Translation',[1033,1200])])])
'''
