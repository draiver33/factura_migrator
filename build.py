import os
import sys
import subprocess
import re
from pathlib import Path

def get_next_version(current_version):
    parts = current_version.split('.')
    if len(parts) < 3:
        parts = parts + ['0'] * (3 - len(parts))
    # Increment patch version
    try:
        parts[-1] = str(int(parts[-1]) + 1)
    except ValueError:
        parts[-1] = "1"
    return '.'.join(parts)

def generate_version_info_content(version):
    # Parse version into a tuple of 4 integers (major, minor, patch, build)
    parts = version.split('.')
    version_tuple = [0, 0, 0, 0]
    for i in range(min(len(parts), 4)):
        try:
            version_tuple[i] = int(parts[i])
        except ValueError:
            pass
    
    version_tuple_str = f"({version_tuple[0]}, {version_tuple[1]}, {version_tuple[2]}, {version_tuple[3]})"
    
    return f"""# UTF-8
#
# For more details about fixed file info 'ffi' fields see
# http://msdn.microsoft.com/en-us/library/ms646997.aspx
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple_str},
    prodvers={version_tuple_str},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        '040904b0',
        [StringStruct('CompanyName', 'draiver'),
         StringStruct('FileDescription', 'Migrador de Facturas PSKLOUD - AdaptaPro'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', 'MigradorFacturas'),
         StringStruct('LegalCopyright', 'Copyright (c) 2026 draiver'),
         StringStruct('OriginalFilename', 'MigradorFacturas.exe'),
         StringStruct('ProductName', 'Migrador de Facturas'),
         StringStruct('ProductVersion', '{version}')])
      ]), 
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

def main():
    root_dir = Path(__file__).parent.resolve()
    version_file = root_dir / "version.txt"
    version_py = root_dir / "src" / "utils" / "version.py"
    version_info_txt = root_dir / "version_info.txt"
    
    # 1. Determinar la versión actual y la siguiente
    if version_file.exists():
        with open(version_file, "r") as f:
            current_version = f.read().strip()
        next_version = get_next_version(current_version)
    else:
        # El usuario pidió empezar en 1.0.2
        next_version = "1.0.2"
        
    print(f"Versión de compilación: {next_version}")
    
    # 2. Guardar la nueva versión en version.txt
    with open(version_file, "w") as f:
        f.write(next_version)
        
    # 3. Guardar la nueva versión en src/utils/version.py
    os.makedirs(version_py.parent, exist_ok=True)
    with open(version_py, "w", encoding="utf-8") as f:
        f.write(f'__version__ = "{next_version}"\n')
        
    # 4. Generar el archivo version_info.txt para PyInstaller
    version_info_content = generate_version_info_content(next_version)
    with open(version_info_txt, "w", encoding="utf-8") as f:
        f.write(version_info_content)
        
    # 5. Asegurarse de que exista el archivo .env temporal para PyInstaller
    env_file = root_dir / ".env"
    if not env_file.exists():
        print("Creando .env temporal a partir de dist.env.bak...")
        dist_env_bak = root_dir / "dist.env.bak"
        if dist_env_bak.exists():
            import shutil
            shutil.copy(dist_env_bak, env_file)
        else:
            with open(env_file, "w") as f:
                f.write("# Archivo temporal de variables de entorno para compilacion\n")
                
    # 6. Ejecutar compilación con PyInstaller
    print("Iniciando compilación con PyInstaller...")
    # Usar el ejecutable de python del entorno virtual si está disponible
    venv_pyinstaller = root_dir / "venv" / "Scripts" / "pyinstaller.exe"
    if venv_pyinstaller.exists():
        cmd = [str(venv_pyinstaller), "MigradorFacturas.spec", "--clean"]
    else:
        cmd = ["pyinstaller", "MigradorFacturas.spec", "--clean"]
        
    print(f"Ejecutando: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(root_dir))
    
    if result.returncode == 0:
        print(f"¡Compilación exitosa! Ejecutable creado con versión {next_version}")
    else:
        print("Error durante la compilación.")
        sys.exit(result.returncode)

if __name__ == "__main__":
    main()
