#!/bin/bash

# check if we need to move back to the root of the project folder
if [ "$(basename "$PWD")" = "scripts" ]; then
	cd ..
fi

mode="--onefile"
dist="./dist/release"
name="Blender Launcher"
if [ "$1" = "--onedir" ]; then
	mode="--onedir"
	dist="./dist/onedir"
	name="Blender Launcher Installer"
fi

PYTHONOPTIMIZE=2 pyinstaller \
	--hidden-import "pynput.keyboard._xorg" \
	--hidden-import "pynput.mouse._xorg" \
	--hidden-import "python-xlib" \
	--clean \
	--noconfirm \
	--noconsole \
	--noupx \
	"$mode" \
	--name="$name" \
    --add-data="source/resources/localization/*.yml:localization" \
	--add-data="source/resources/api/blender_launcher_api.json:files" \
	--distpath="$dist" \
	source/main.py
