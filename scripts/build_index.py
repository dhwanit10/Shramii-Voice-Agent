"""Build the search index for the knowledge base.

python -m scripts.build_index             build only if something changed
python -m scripts.build_index --rebuild   always build again
"""

import argparse
import sys

from app.rag import index_status, open_index
from app.services.llm import describe_error


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the knowledge base index.")
    parser.add_argument("--rebuild", action="store_true", help="build again even if up to date")
    arguments = parser.parse_args()

    try:
        open_index(rebuild=arguments.rebuild)
    except Exception as error:
        print(f"Could not build the index: {describe_error(error)}", file=sys.stderr)
        return 1

    status = index_status()
    print(status.message)
    print(f"{status.documents} documents, {status.embedding_model}, {status.metric} distance")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
