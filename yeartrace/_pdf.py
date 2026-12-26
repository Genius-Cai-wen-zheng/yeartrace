import json
import sys
from pathlib import Path

from .files import pdf_worker

if __name__ == "__main__":
    print(json.dumps(pdf_worker(Path(sys.argv[1]))))
