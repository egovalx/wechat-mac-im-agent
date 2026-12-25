"""Conservative send policy shared between desktop and isolated test surfaces."""

import logging
import time

from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.action.message_sender import TARGET_MISMATCH, WeChatMessageSender
from src.action.system_automation import MacOSSystemAutomation

from .whitelist import contact_key

_logger = logging.getLogger("src.message_sender")

_AX_READ_COMPOSER_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            if not frontmost then return ""
            try
                set fe to value of attribute "AXFocusedUIElement"
                set r to (value of attribute "AXRole" of fe) as text
                if r is in {"AXTextArea", "AXTextField"} then
                    set v to value of attribute "AXValue" of fe
                    if v is not missing value then
                        set ph to ""
                        try
                            set phVal to value of attribute "AXPlaceholderValue" of fe
                            if phVal is not missing value then set ph to phVal as text
                        end try
                        set txt to v as text
                        if txt is not ph then return txt
                    end if
                end if
            end try
            return ""
        end tell
    end tell
'''

_VERIFY_MENU_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            if not frontmost then error "WeChat is not frontmost"
            set didSelect to false
            set didCopy to false
            set editMenu to missing value
            try
                repeat with mbi in (every menu bar item of menu bar 1)
                    try
                        set mbName to name of mbi
                        if mbName is in {"编辑", "編輯", "Edit"} then
                            set editMenu to menu 1 of mbi
                            exit repeat
                        end if
                    end try
                end repeat
            end try
            if editMenu is not missing value then
                repeat with mi in (every menu item of editMenu)
                    set nm to ""
                    try
                        set v to name of mi
                        if v is not missing value then set nm to v as text
                    end try
                    set ch to ""
                    try
                        set v to value of attribute "AXMenuItemCmdChar" of mi
                        if v is not missing value then set ch to v as text
                    end try
                    set mods to -1
                    try
                        set v to value of attribute "AXMenuItemCmdModifiers" of mi
                        if v is missing value then
                            set mods to 0
                        else
                            set mods to v
                        end if
                    end try
                    if (nm is in {"全选", "全部选择", "选择全部", "全選", "全部選擇", "Select All"}) or ((ch is "A" or ch is "a") and mods is 0) then
                        try
                            click mi
                            set didSelect to true
                        end try
                        exit repeat
                    end if
                end repeat
            end if
            if not didSelect then
                keystroke "a" using command down
            end if
            delay 0.15
            if editMenu is not missing value then
                repeat with mi in (every menu item of editMenu)
                    set nm to ""
                    try
                        set v to name of mi
                        if v is not missing value then set nm to v as text
                    end try
                    set ch to ""
                    try
                        set v to value of attribute "AXMenuItemCmdChar" of mi
                        if v is not missing value then set ch to v as text
                    end try
                    set mods to -1
                    try
                        set v to value of attribute "AXMenuItemCmdModifiers" of mi
                        if v is missing value then
                            set mods to 0
                        else
                            set mods to v
                        end if
                    end try
                    if (nm is in {"复制", "拷贝", "複製", "拷貝", "Copy"}) or ((ch is "C" or ch is "c") and mods is 0) then
                        try
                            click mi
                            set didCopy to true
                        end try
                        exit repeat
                    end if
                end repeat
            end if
            if not didCopy then
                keystroke "c" using command down
            end if
            delay 0.2
        end tell
    end tell
'''

_COPY_MENU_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            if not frontmost then error "WeChat is not frontmost"
            set didCopy to false
            try
                click menu item "拷贝" of menu 1 of menu bar item "编辑" of menu bar 1
                set didCopy to true
            on error
                try
                    click menu item "复制" of menu 1 of menu bar item "编辑" of menu bar 1
                    set didCopy to true
                on error
                    try
                        click menu item "Copy" of menu 1 of menu bar item "Edit" of menu bar 1
                        set didCopy to true
                    on error
                        try
                            repeat with mbi in (every menu bar item of menu bar 1)
                                try
                                    if (name of mbi) is in {"编辑", "編輯", "Edit"} then
                                        repeat with mi in (every menu item of menu 1 of mbi)
                                            set ch to ""
                                            try
                                                set v to value of attribute "AXMenuItemCmdChar" of mi
                                                if v is not missing value then set ch to v as text
                                            end try
                                            set mods to -1
                                            try
                                                set v to value of attribute "AXMenuItemCmdModifiers" of mi
                                                if v is missing value then
                                                    set mods to 0
                                                else
                                                    set mods to v
                                                end if
                                            end try
                                            if (ch is "C" or ch is "c") and mods is 0 then
                                                try
                                                    click mi
                                                    set didCopy to true
                                                end try
                                                exit repeat
                                            end if
                                        end repeat
                                        exit repeat
                                    end if
                                end try
                            end repeat
                        end try
                    end try
                end try
            end try
            if not didCopy then
                key code 8 using command down
            end if
            delay 0.08
        end tell
    end tell
'''

_VERIFY_ARROW_SELECT_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            if not frontmost then error "WeChat is not frontmost"
            key code 125 using command down
            delay 0.08
            key code 126 using {command down, shift down}
            delay 0.15
        end tell
    end tell
'''

_VERIFY_DIAG_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            set roleStr to "unknown"
            set valLen to -1
            try
                set fe to value of attribute "AXFocusedUIElement"
                set roleStr to (value of attribute "AXRole" of fe) as text
                set v to value of attribute "AXValue" of fe
                if v is not missing value then set valLen to length of (v as text)
            end try
            set itemList to ""
            try
                repeat with mbi in (every menu bar item of menu bar 1)
                    try
                        if (name of mbi) is in {"编辑", "編輯", "Edit"} then
                            repeat with mi in (every menu item of menu 1 of mbi)
                                try
                                    set nm to name of mi
                                    if nm is not missing value then
                                        set ch to ""
                                        try
                                            set cv to value of attribute "AXMenuItemCmdChar" of mi
                                            if cv is not missing value then set ch to (cv as text)
                                        end try
                                        set itemList to itemList & (nm as text) & "(" & ch & "),"
                                    end if
                                end try
                            end repeat
                            exit repeat
                        end if
                    end try
                end repeat
            end try
            return "role=" & roleStr & " ax_len=" & valLen & " edit=[" & itemList & "]"
        end tell
    end tell
'''


class PrivateSender(WeChatMessageSender):
    """The personal assistant requires an exact private title even at paste/Return time."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._last_verified_text = ""
        self._expect_nonempty = False
        self._used_drag_select = False

    def _require_target(self, chat_name):
        actual = self._read_chat_title()
        if (
            not chat_name
            or not actual
            or _is_group_chat_name(actual)
            or contact_key(actual) != contact_key(chat_name)
        ):
            raise RuntimeError(TARGET_MISMATCH)

    def _paste(self, delay: float, chat_name: str) -> tuple[int, str]:
        """Prefer fast direct Edit->Paste click (1 IPC call), falling back to menu scan & key code 9."""
        self._require_target(chat_name)
        self._expect_nonempty = True
        script = f'''
            tell application "System Events"
                tell process "WeChat"
                    if not frontmost then error "WeChat is not frontmost"
                    set pasted to false
                    try
                        click menu item "粘贴" of menu 1 of menu bar item "编辑" of menu bar 1
                        set pasted to true
                    on error
                        try
                            click menu item "Paste" of menu 1 of menu bar item "Edit" of menu bar 1
                            set pasted to true
                        on error
                            try
                                repeat with mbi in (every menu bar item of menu bar 1)
                                    try
                                        if (name of mbi) is in {{"编辑", "編輯", "Edit"}} then
                                            repeat with mi in (every menu item of menu 1 of mbi)
                                                set nm to ""
                                                try
                                                    set v to name of mi
                                                    if v is not missing value then set nm to v as text
                                                end try
                                                set ch to ""
                                                try
                                                    set v to value of attribute "AXMenuItemCmdChar" of mi
                                                    if v is not missing value then set ch to v as text
                                                end try
                                                set mods to -1
                                                try
                                                    set v to value of attribute "AXMenuItemCmdModifiers" of mi
                                                    if v is missing value then
                                                        set mods to 0
                                                    else
                                                        set mods to v
                                                    end if
                                                end try
                                                if (nm is in {{"粘贴", "貼上", "Paste"}}) or ((ch is "V" or ch is "v") and mods is 0) then
                                                    try
                                                        click mi
                                                        set pasted to true
                                                    end try
                                                    exit repeat
                                                end if
                                            end repeat
                                            exit repeat
                                        end if
                                    end try
                                end repeat
                            end try
                        end try
                    end try
                    if not pasted then
                        key code 9 using command down
                    end if
                    delay {delay}
                end tell
            end tell
        '''
        rc, _, stderr = self.automation.run_applescript(script, timeout=5)
        return rc, stderr[:200]

    def _read_focused_ax_text(self) -> str:
        """Read non-empty text directly from WeChat's focused AXTextArea/AXTextField when exposed by Qt/AppKit."""
        rc, stdout, _ = self.automation.run_applescript(_AX_READ_COMPOSER_SCRIPT, timeout=3)
        if rc != 0 or not stdout:
            return ""
        text = stdout.rstrip("\r\n")
        return text if text.strip() else ""

    def _log_verify_diagnostics(self, extra: str = "") -> None:
        rc, stdout, stderr = self.automation.run_applescript(_VERIFY_DIAG_SCRIPT, timeout=3)
        info = stdout.strip() if rc == 0 and stdout.strip() else f"diag_rc={rc} err={stderr[:120]}"
        suffix = f" {extra}" if extra else ""
        _logger.error("[Sender] verify 回读为空，诊断信息: %s%s", info, suffix)

    def _drag_select_composer(self) -> bool:
        """Select all text in WeChat 4.x's composer by mouse drag (bottom-right -> top-left)."""
        drag = getattr(self.automation, "drag_select", None)
        if not callable(drag):
            return False
        ok, rect, _ = self.automation.get_window_rect("WeChat")
        if not ok or rect is None or rect.width < 300 or rect.height < 200:
            return False
        # Start 14pt above the green Send button (inside bottom-right of composer),
        # drag past the top-left of the composer while Qt holds mouse capture so every line is selected.
        x1 = int(rect.x + rect.width - 24)
        y1 = int(rect.y + rect.height - 56)
        x2 = int(rect.x + max(60, int(rect.width * 0.12)))
        y2 = int(rect.y + max(80, rect.height - max(150, int(rect.height * 0.30))))
        return bool(drag(x1, y1, x2, y2))

    def _verify(self) -> tuple[str, int, int]:
        """Verify composer text with low latency:
        - On DesktopControls (drag_select available): drag-select composer + direct Edit->Copy (~0.25s) first,
          avoiding slow dead AXValue / Edit->Select-All scans on WeChat 4.x.
        - If still empty right after a paste (or when drag_select is unavailable): fall back to AXValue,
          Edit menu Select All + Copy, and Cmd+Down/Shift+Cmd+Up + Edit->Copy, logging diagnostics on failure.
        """
        expect_nonempty = self._expect_nonempty
        self._expect_nonempty = False
        self._used_drag_select = False
        is_desktop = isinstance(self.automation, MacOSSystemAutomation)
        has_drag = is_desktop and callable(getattr(self.automation, "drag_select", None))

        if has_drag:
            drag_ok = self._drag_select_composer()
            if drag_ok:
                self._used_drag_select = True
                verify_rc, _, _ = self.automation.run_applescript(_COPY_MENU_SCRIPT, timeout=5)
                ok, pasted_text = self.automation.get_clipboard_text()
                pbpaste_rc = 0 if ok else 1
                if not ok:
                    pasted_text = ""
                if pasted_text or not expect_nonempty:
                    self._last_verified_text = pasted_text
                    return pasted_text, verify_rc, pbpaste_rc
            # Only when drag-select returned empty right after a paste: try AXValue / Cmd+A / arrow fallbacks
            ax_text = self._read_focused_ax_text()
            if ax_text:
                self._last_verified_text = ax_text
                return ax_text, 0, 0
            self._clear_clipboard()
            verify_rc, _, _ = self.automation.run_applescript(_VERIFY_MENU_SCRIPT, timeout=5)
            ok, pasted_text = self.automation.get_clipboard_text()
            pbpaste_rc = 0 if ok else 1
            if ok and pasted_text:
                self._last_verified_text = pasted_text
                return pasted_text, verify_rc, pbpaste_rc
            self._clear_clipboard()
            self.automation.run_applescript(_VERIFY_ARROW_SELECT_SCRIPT, timeout=5)
            copy_rc3, _, _ = self.automation.run_applescript(_COPY_MENU_SCRIPT, timeout=5)
            ok3, pasted_text3 = self.automation.get_clipboard_text()
            if ok3 and pasted_text3:
                self._last_verified_text = pasted_text3
                return pasted_text3, copy_rc3, 0
            self._log_verify_diagnostics(extra=f"drag_ok={drag_ok}")
            self._last_verified_text = ""
            return "", verify_rc, pbpaste_rc

        if is_desktop:
            ax_text = self._read_focused_ax_text()
            if ax_text:
                self._last_verified_text = ax_text
                return ax_text, 0, 0

        verify_rc, _, _ = self.automation.run_applescript(_VERIFY_MENU_SCRIPT, timeout=5)
        ok, pasted_text = self.automation.get_clipboard_text()
        pbpaste_rc = 0 if ok else 1
        if not ok:
            pasted_text = ""

        if is_desktop and expect_nonempty and not pasted_text:
            self._clear_clipboard()
            self.automation.run_applescript(_VERIFY_ARROW_SELECT_SCRIPT, timeout=5)
            copy_rc3, _, _ = self.automation.run_applescript(_COPY_MENU_SCRIPT, timeout=5)
            ok3, pasted_text3 = self.automation.get_clipboard_text()
            if ok3 and pasted_text3:
                pasted_text = pasted_text3
                verify_rc = copy_rc3
                pbpaste_rc = 0
            else:
                self._log_verify_diagnostics(extra="drag_ok=False")

        self._last_verified_text = pasted_text
        return pasted_text, verify_rc, pbpaste_rc

    def _focus_input(self):
        self._expect_nonempty = False
        rc, error = super()._focus_input()
        if rc:
            return rc, error
        self._clear_clipboard()
        text, copied, read = self._verify()
        if copied or read or text:
            raise RuntimeError("输入框已有草稿或无法确认内容，停止粘贴")
        if self._used_drag_select:
            ok, rect, _ = self.automation.get_window_rect("WeChat")
            if ok and rect is not None:
                self.automation.click_at(int(rect.x + rect.width * 0.62), int(rect.y + rect.height - 82))
                time.sleep(0.04)
        return 0, ""

    def _send_return(self, chat_name: str) -> tuple[int, str]:
        """On real macOS WeChat 4.x, click the bottom-right Send button directly (works regardless of Enter/Cmd+Enter or IME),
        and fall back to hardware Return (key code 36) only if the composer still holds text (e.g. WeChat 3.x).
        """
        if not isinstance(self.automation, MacOSSystemAutomation):
            return super()._send_return(chat_name)
        self._require_target(chat_name)
        ok, rect, _ = self.automation.get_window_rect("WeChat")
        if ok and rect and rect.width >= 300 and rect.height >= 200:
            send_x = int(rect.x + rect.width - 39)
            send_y = int(rect.y + rect.height - 30)
            if self.automation.click_at(send_x, send_y):
                time.sleep(0.22)
                self._clear_clipboard()
                remaining, _, _ = self._verify()
                if not remaining:
                    return 0, ""
            # Ensure focus returns to composer (deselecting any highlight) before Return fallback
            self.automation.click_at(int(rect.x + rect.width * 0.62), int(rect.y + rect.height - 82))
            time.sleep(0.06)
        # Fallback for WeChat 3.x (no Send button at bottom-right): deselect + hardware Return (key code 36)
        self._require_target(chat_name)
        script = '''
            tell application "System Events"
                tell process "WeChat"
                    if not frontmost then error "WeChat is not frontmost"
                    key code 124
                    delay 0.05
                    key code 36
                end tell
            end tell
        '''
        rc, _, stderr = self.automation.run_applescript(script, timeout=5)
        return rc, stderr[:200]

    def _clear_input(self, chat_name):
        # Upstream normally deletes an unexpected draft and retries. Leave it for manual inspection.
        if not self._last_verified_text:
            raise RuntimeError("输入框未粘贴成功（未获焦点或被输入法拦截），停止重试")
        raise RuntimeError(f"输入内容与生成结果不一致（读到 {len(self._last_verified_text)} 字），停止重试")
