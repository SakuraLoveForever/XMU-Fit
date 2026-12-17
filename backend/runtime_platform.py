"""Platform selection keeps existing Windows entry-point names compatible."""
import sys
if sys.platform == 'darwin':
    from macos.runtime import MacRuntime as WindowsRuntime, MacNative as WindowsNative, SingleInstance
else:
    from windows.runtime import WindowsRuntime, WindowsNative, SingleInstance
