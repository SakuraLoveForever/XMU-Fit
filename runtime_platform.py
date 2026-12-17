"""Platform selection keeps existing Windows entry-point names compatible."""
import sys
if sys.platform == 'darwin':
    from runtime_macos import MacRuntime as WindowsRuntime, MacNative as WindowsNative, SingleInstance
else:
    from runtime_windows import WindowsRuntime, WindowsNative, SingleInstance
