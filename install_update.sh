#!/bin/bash
# ConfigCode automatic install/update script

set -e

INSTALL_DIR="/Applications"
FINAL_APP_NAME="ConfigCode.app"
OLD_APP="$INSTALL_DIR/$FINAL_APP_NAME"

echo "=========================================="
echo "ConfigCode Installer / Updater"
echo "=========================================="

# Locate ConfigCode*.app (supports versioned app names)
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
NEW_APP=""

# Try several possible locations using a wildcard for ConfigCode*.app
if [ -n "$(find "$SCRIPT_DIR" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null)" ]; then
    NEW_APP=$(find "$SCRIPT_DIR" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null | head -1)
elif [ -n "$(find "$SCRIPT_DIR/.." -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null)" ]; then
    NEW_APP=$(find "$SCRIPT_DIR/.." -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null | head -1)
elif [ -n "$(find "/Volumes/ConfigCode" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null)" ]; then
    NEW_APP=$(find "/Volumes/ConfigCode" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null | head -1)
elif [ -n "$(find "/Volumes/ConfigCode" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null)" ]; then
    NEW_APP=$(find "/Volumes/ConfigCode" -maxdepth 1 -name "ConfigCode*.app" -type d 2>/dev/null | head -1)
else
    # Search the current and parent directories (supports deeper nesting)
    FOUND=$(find "$SCRIPT_DIR" "$SCRIPT_DIR/.." -maxdepth 2 -name "ConfigCode*.app" -type d 2>/dev/null | head -1)
    if [ -n "$FOUND" ]; then
        NEW_APP="$FOUND"
    fi
fi

# Check whether an application was found
if [ -z "$NEW_APP" ] || [ ! -d "$NEW_APP" ]; then
    echo "❌ Error: could not find ConfigCode*.app"
    echo ""
    echo "Try the following:"
    echo "  1. Drag ConfigCode.app into the /Applications folder manually"
    echo "  2. Make sure this script is in the same folder as ConfigCode*.app"
    echo "  3. Run this script from the mounted DMG volume"
    echo ""
    echo "Searched paths:"
    echo "  - $SCRIPT_DIR"
    echo "  - /Volumes/ConfigCode"
    echo "  - /Volumes/ConfigCode"
    echo ""
    echo "Debug info:"
    ls -la "$SCRIPT_DIR" 2>/dev/null || echo "  Unable to list the current directory"
    exit 1
fi

echo "✓ Found application: $NEW_APP"

# Check for an existing installation
if [ -d "$OLD_APP" ]; then
    echo "Existing installation detected"
    
    # Read version numbers
    OLD_VERSION=$(defaults read "$OLD_APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo "unknown")
    NEW_VERSION=$(defaults read "$NEW_APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo "unknown")
    
    echo "Current version: $OLD_VERSION"
    echo "New version: $NEW_VERSION"
    echo ""
    
    # Ask whether to replace
    read -p "Replace the old version? (y/n) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "Backing up the old version..."
        BACKUP_NAME="$OLD_APP.backup.$(date +%Y%m%d_%H%M%S)"
        mv "$OLD_APP" "$BACKUP_NAME"
        echo "✓ Old version backed up to: $BACKUP_NAME"
    else
        echo "Installation cancelled"
        exit 0
    fi
else
    echo "First-time ConfigCode installation"
fi

# Copy the new version (renamed to the standard app name)
echo "Installing the new version..."
cp -R "$NEW_APP" "$OLD_APP"

# Remove quarantine attribute
echo "Removing quarantine attribute..."
xattr -dr com.apple.quarantine "$OLD_APP" 2>/dev/null || true

# Verify installation
if [ -d "$OLD_APP" ]; then
    echo ""
    echo "✓ Installation complete!"
    echo ""
    echo "You can now launch ConfigCode from:"
    echo "  - Launchpad"
    echo "  - Applications folder"
    echo "  - Spotlight search"
    echo ""
    echo "If you see an \"app is damaged\" error, run:"
    echo "  xattr -cr /Applications/ConfigCode.app"
    echo "=========================================="
else
    echo ""
    echo "❌ Installation failed"
    echo "Please drag ConfigCode.app into the Applications folder manually"
    exit 1
fi
