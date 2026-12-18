import orca

from .page import PrintChat


@orca.plugin
class PrintChatPlugin(orca.base):
    def register_capabilities(self):
        orca.request_permissions(fs_readwrite=["plugin data", "~/.cache/print-chat"], process=["claude", "python", "pancakeslicer", "bash"],
                                 network=["https://claude.ai", "https://api.anthropic.com", "https://pypi.org"], threading=True)
        orca.register_capability(PrintChat)
