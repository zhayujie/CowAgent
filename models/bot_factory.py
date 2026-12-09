"""
channel factory
"""
from common import const


def create_bot(bot_type, credential_bot_type=None):
    """
    create a bot_type instance
    :param bot_type: bot type code
    :param credential_bot_type: the provider whose credentials the instance
        should use, when that differs from the globally configured one. A turn
        routed to another provider (an engaged chat fallback) passes the
        fallback's own ``custom:<id>`` so the instance sends that provider's
        model id to that provider's api_base. ``None`` (every other caller)
        keeps the historical behavior of reading the global ``bot_type``.
    :return: bot instance
    """
    if bot_type == const.BAIDU:
        # 替换Baidu Unit为Baidu文心千帆对话接口
        # from models.baidu.baidu_unit_bot import BaiduUnitBot
        # return BaiduUnitBot()
        from models.baidu.baidu_wenxin import BaiduWenxinBot
        return BaiduWenxinBot()

    elif bot_type == const.DEEPSEEK:
        from models.deepseek.deepseek_bot import DeepSeekBot
        return DeepSeekBot()

    elif bot_type == const.QIANFAN:
        from models.qianfan.qianfan_bot import QianfanBot
        return QianfanBot()

    elif bot_type == const.MIMO:
        from models.mimo.mimo_bot import MimoBot
        return MimoBot()

    elif bot_type == const.CODEX:
        from models.codex.codex_bot import CodexBot
        return CodexBot()

    elif bot_type in (const.OPENAI, const.CHATGPT, const.CUSTOM) or bot_type.startswith("custom:"):  # OpenAI-compatible API
        from models.chatgpt.chat_gpt_bot import ChatGPTBot
        return ChatGPTBot(credential_bot_type)

    elif bot_type == const.COWAGENT:  # OpenAI-compatible, with its own credentials
        from models.chatgpt.chat_gpt_bot import ChatGPTBot
        return ChatGPTBot(credential_bot_type or const.COWAGENT)

    elif bot_type == const.ITERACOMPUTE:  # OpenAI-compatible, with its own credentials
        from models.chatgpt.chat_gpt_bot import ChatGPTBot
        return ChatGPTBot(credential_bot_type or const.ITERACOMPUTE)

    elif bot_type == const.OPEN_AI:
        # OpenAI 官方对话模型API
        from models.openai.open_ai_bot import OpenAIBot
        return OpenAIBot()

    elif bot_type == const.CHATGPTONAZURE:
        # Azure chatgpt service https://azure.microsoft.com/en-in/products/cognitive-services/openai-service/
        from models.chatgpt.chat_gpt_bot import AzureChatGPTBot
        return AzureChatGPTBot()

    elif bot_type == const.XUNFEI:
        from models.xunfei.xunfei_spark_bot import XunFeiBot
        return XunFeiBot()

    elif bot_type == const.LINKAI:
        from models.linkai.link_ai_bot import LinkAIBot
        return LinkAIBot()

    elif bot_type == const.CLAUDEAPI:
        from models.claudeapi.claude_api_bot import ClaudeAPIBot
        return ClaudeAPIBot()
    elif bot_type in (const.QWEN, const.QWEN_DASHSCOPE):
        from models.dashscope.dashscope_bot import DashscopeBot
        return DashscopeBot()
    elif bot_type == const.GEMINI:
        from models.gemini.google_gemini_bot import GoogleGeminiBot
        return GoogleGeminiBot()

    elif bot_type == const.ZHIPU_AI or bot_type == "glm-4":  # "glm-4" kept for backward compatibility
        from models.zhipuai.zhipuai_bot import ZHIPUAIBot
        return ZHIPUAIBot()

    elif bot_type == const.MOONSHOT:
        from models.moonshot.moonshot_bot import MoonshotBot
        return MoonshotBot()
    
    elif bot_type == const.MiniMax:
        from models.minimax.minimax_bot import MinimaxBot
        return MinimaxBot()

    elif bot_type == const.MODELSCOPE:
        from models.modelscope.modelscope_bot import ModelScopeBot
        return ModelScopeBot()

    elif bot_type == const.DOUBAO:
        from models.doubao.doubao_bot import DoubaoBot
        return DoubaoBot()

    from agent import plugin
    factory = plugin.provider_factory(bot_type)
    if factory is not None:
        return factory()

    raise RuntimeError
