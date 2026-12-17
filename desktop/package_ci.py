"""Collect redistribution notices and assemble the existing Windows layout."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tomllib
import zipfile


def notices():
    texts = {}

    def collect(folder, name):
        for file in sorted(folder.iterdir()):
            if file.is_file() and file.name.lower().startswith(('license', 'notice', 'copying', 'licence')):
                try:
                    body = file.read_text(encoding='utf-8').strip()
                except UnicodeDecodeError:
                    continue
                if body:
                    texts.setdefault(body, set()).add(name)

    for name in ('react', 'react-dom', 'scheduler', 'lucide-react', '@tauri-apps/api'):
        collect(Path('desktop/node_modules') / name, name)
    registry = Path.home() / '.cargo/registry/src'
    for package in tomllib.loads(Path('desktop/src-tauri/Cargo.lock').read_text(encoding='utf-8'))['package']:
        name = package['name'] + '-' + package['version']
        for folder in registry.glob('*/' + name):
            collect(folder, name)
    if sys.platform == 'darwin':
        import importlib.metadata
        for dist in importlib.metadata.distributions():
            for item in dist.files or ():
                if '.dist-info/' in str(item) and item.name.lower().startswith(('license', 'notice', 'copying')):
                    body = Path(dist.locate_file(item)).read_text(encoding='utf-8', errors='replace').strip()
                    if body:
                        texts.setdefault(body, set()).add(dist.name)
    return '\n\n'.join(' / '.join(sorted(names)) + '\n' + '-' * 70 + '\n' + body
                       for body, names in texts.items())


def windows():
    out = Path('desktop/dist-win')
    out.mkdir(exist_ok=True)
    package = out / 'XMU-Fit-Windows-x64.zip'
    tracked = subprocess.check_output(['git', 'ls-files', '-z']).decode().split('\0')
    files = {name: Path(name) for name in tracked if name and not name.startswith(
        ('tests/', 'validation/', '.', 'desktop/', 'backend/macos/'))}
    files['desktop/Fitness.exe'] = Path('desktop/src-tauri/target/release/fitness.exe')
    for path in [Path('desktop/README.md'), Path('desktop/src-tauri/icon.png'),
                 Path('desktop/web/index.html'), *Path('desktop/web/assets').glob('*')]:
        files[path.as_posix()] = path
    with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, path in files.items():
            archive.write(path, 'XMU-Fit/' + name)
        archive.writestr('XMU-Fit/THIRD-PARTY-NOTICES.txt', notices())
    with zipfile.ZipFile(package) as archive:
        assert archive.testzip() is None
    package.with_suffix('.sha256').write_text(sha256(package.read_bytes()).hexdigest() +
                                             '  ' + package.name + '\n', encoding='ascii')


if __name__ == '__main__':
    if sys.platform == 'darwin':
        Path(sys.argv[1]).write_text(notices(), encoding='utf-8')
    else:
        windows()
