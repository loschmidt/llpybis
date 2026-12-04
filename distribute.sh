#!/bin/bash
rm -rf dist
python -m build
twine upload --repository nexus dist/llpybis-*.tar.gz