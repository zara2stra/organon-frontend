#!/bin/bash
pyinstaller organon.py --onefile
echo "Run this if you're happy with the results: cp dist/organon ~/bin/organon"