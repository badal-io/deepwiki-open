import json
import os
from pathlib import Path

root = Path(__file__).resolve().parents[1]
src = root / 'shared' / 'constants' / 'repoTypes.json'
dst = root / 'api' / 'generated' / 'repo_types.py'

def main():
    if not src.exists():
        print('Missing shared/constants/repoTypes.json', flush=True)
        raise SystemExit(1)
    data = json.loads(src.read_text(encoding='utf-8'))
    values = data.get('repoTypes', [])
    literals = ', '.join([f'"{v}"' for v in values])
    content = (
        "# AUTO-GENERATED. Do not edit manually.\n"
        "from typing import Literal\n"
        f"RepoType = Literal[{literals}]\n"
        f"REPO_TYPES = [{literals}]\n"
    )
    os.makedirs(dst.parent, exist_ok=True)
    dst.write_text(content, encoding='utf-8')
    print('Generated', dst, flush=True)

if __name__ == '__main__':
    main()


