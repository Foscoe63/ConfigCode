#!/bin/bash
# ConfigCode macOS startup diagnostics script

echo "=========================================="
echo "ConfigCode macOS Startup Diagnostics Tool"
echo "=========================================="

APP_PATH="/Applications/ConfigCode.app"

# 1. Check whether the application is installed
if [ ! -d "$APP_PATH" ]; then
    echo "❌ Application is not installed in /Applications/"
    echo "Please drag ConfigCode.app into the Applications folder"
    exit 1
fi

echo "✓ Application is installed"

# 2. Check quarantine attribute
echo ""
echo "Checking quarantine attribute..."
QUARANTINE=$(xattr -l "$APP_PATH" | grep com.apple.quarantine)
if [ -n "$QUARANTINE" ]; then
    echo "⚠️  Quarantine attribute detected"
    echo "Removing..."
    xattr -dr com.apple.quarantine "$APP_PATH"
    echo "✓ Quarantine attribute removed"
else
    echo "✓ No quarantine attribute"
fi

# 3. Check code signature
echo ""
echo "Checking code signature..."
codesign -vvv "$APP_PATH" 2>&1 | head -5

# 4. Check application architecture
echo ""
echo "Checking application architecture..."
file "$APP_PATH/Contents/MacOS"/*

# 5. Check system architecture
echo ""
echo "Checking system architecture..."
echo "CPU: $(uname -m)"
echo "macOS: $(sw_vers -productVersion)"

# 6. Try to launch and capture errors
echo ""
echo "Attempting to launch the application..."
echo "If the application fails to start, check the error messages below:"
echo ""
"$APP_PATH/Contents/MacOS"/* 2>&1 &
APP_PID=$!

sleep 3

if ps -p $APP_PID > /dev/null 2>&1; then
    echo "✓ Application started successfully (PID: $APP_PID)"
else
    echo "❌ Application failed to start"
    echo ""
    echo "Check system logs for detailed errors:"
    echo "  log show --predicate 'process == \"ConfigCode\"' --last 1m"
    echo ""
    echo "Or check crash logs:"
    echo "  ~/Library/Logs/ConfigCode/"
fi

echo ""
echo "=========================================="
echo "Diagnostics complete"
echo "=========================================="
