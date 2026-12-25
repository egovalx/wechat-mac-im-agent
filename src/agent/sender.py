"""Conservative send policy shared between desktop and isolated test surfaces."""

from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.action.message_sender import TARGET_MISMATCH, WeChatMessageSender

from .whitelist import contact_key


class PrivateSender(WeChatMessageSender):
    """The personal assistant requires an exact private title even at paste/Return time."""

    def _require_target(self, chat_name):
        actual = self._read_chat_title()
        if (
            not chat_name
            or not actual
            or _is_group_chat_name(actual)
            or contact_key(actual) != contact_key(chat_name)
        ):
            raise RuntimeError(TARGET_MISMATCH)

    def _focus_input(self):
        rc, error = super()._focus_input()
        if rc:
            return rc, error
        self._clear_clipboard()
        text, copied, read = self._verify()
        if copied or read or text:
            raise RuntimeError("输入框已有草稿或无法确认内容，停止粘贴")
        return 0, ""

    def _clear_input(self, chat_name):
        # Upstream normally deletes an unexpected draft and retries. Leave it for manual inspection.
        raise RuntimeError("输入内容与生成结果不一致，停止重试")
