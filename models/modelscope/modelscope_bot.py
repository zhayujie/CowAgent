# encoding:utf-8

import json
import time
import requests
from typing import Optional

from models.bot import Bot, read_error_body
from models.openai_compatible_bot import OpenAICompatibleBot
from models.session_manager import SessionManager
from bridge.context import ContextType
from bridge.reply import Reply, ReplyType
from common import const
from common.log import logger
from config import conf, load_config
from .modelscope_session import ModelScopeSession

# An overloaded endpoint can hold the stream open with only ": keep-alive"
# comments. Each one resets the socket read timeout, so without this cap a
# queued request can hang for many minutes.
STREAM_KEEPALIVE_MAX_SECONDS = 180

# ModelScope rotates its online catalog frequently, so gate vision by model
# family instead of maintaining exact model ids. These are the chat models the
# ModelScope provider supports for direct image understanding.
MODELSCOPE_VISION_MODEL_PREFIXES = (
    "qwen/qwen3.5-",
    "qwen/qwen3.8-",
    "qwen/qwen4-",
    "deepseek-ai/deepseek-v4.1-flash-1017",
)


class ModelScopeBot(Bot):

    def __init__(self):
        super().__init__()
        model = conf().get("model") or const.MODELSCOPE_QWEN38_27B
        if model == "modelscope":
            model = const.MODELSCOPE_QWEN38_27B
        self.sessions = SessionManager(ModelScopeSession, model=model)
        self.args = {
            "model": model,
            "temperature": conf().get("temperature", 0.3),
            "top_p": conf().get("top_p", 1.0),
        }
        self.api_key = conf().get("modelscope_api_key")
        self.base_url = conf().get("modelscope_base_url", "https://api-inference.modelscope.cn/v1")
        if self.base_url.endswith("/chat/completions"):
            self.base_url = self.base_url.rsplit("/chat/completions", 1)[0]
        if self.base_url.endswith("/"):
            self.base_url = self.base_url.rstrip("/")
        
        # Cache context for Agent mode usage
        self._last_context = None
        
        logger.info("[MODELSCOPE] base_url configured as: {}".format(self.base_url))

    def reply(self, query, context=None):
        # Cache context for Agent mode usage
        self._last_context = context
        
        if context.type == ContextType.TEXT:
            logger.info("[MODELSCOPE] query={}".format(query))
            
            session_id = context["session_id"]
            reply = None
            clear_memory_commands = conf().get("clear_memory_commands", ["#清除记忆"])
            if query in clear_memory_commands:
                self.sessions.clear_session(session_id)
                reply = Reply(ReplyType.INFO, "记忆已清除")
            elif query == "#清除所有":
                self.sessions.clear_all_session()
                reply = Reply(ReplyType.INFO, "所有人记忆已清除")
            elif query == "#更新配置":
                load_config()
                reply = Reply(ReplyType.INFO, "配置已更新")
            
            if reply:
                return reply
            session = self.sessions.session_query(query, session_id)
            logger.debug("[MODELSCOPE] session query={}".format(session.messages))

            model = context.get("modelscope_model")
            new_args = self.args.copy()
            if model:
                new_args["model"] = model
            
            model_name = new_args["model"]

            # Unified judgment for thinking model
            if self._is_thinking_model(model_name):
                new_args["enable_thinking"] = bool(conf().get("enable_thinking", False))
                reply_content = self.reply_text_stream(session, args=new_args)
            else:
                reply_content = self.reply_text(session, args=new_args)
            
            logger.debug(
                "[MODELSCOPE] new_query={}, session_id={}, reply_cont={}, completion_tokens={}".format(
                    session.messages,
                    session_id,
                    reply_content["content"],
                    reply_content["completion_tokens"],
                )
            )

            if reply_content["completion_tokens"] == 0 and len(reply_content["content"]) > 0:
                # The request failed: forget the question, or the next one is sent after it.
                session.drop_unanswered_query()
                reply = Reply(ReplyType.ERROR, reply_content["content"])
            elif reply_content["completion_tokens"] > 0 and not reply_content["content"]:
                # A thinking model can spend its whole output budget on reasoning and return no text.
                session.drop_unanswered_query()
                reply = Reply(ReplyType.ERROR, "我现在有点累了，等会再来吧")
            elif reply_content["completion_tokens"] > 0:
                self.sessions.session_reply(
                    reply_content["content"],
                    session_id,
                    reply_content["total_tokens"]
                )
                reply = Reply(ReplyType.TEXT, reply_content["content"])
            else:
                reply = Reply(ReplyType.ERROR, reply_content["content"])
                logger.debug("[MODELSCOPE] reply {} used 0 tokens.".format(reply_content))
            
            return reply
            
        elif context.type == ContextType.IMAGE_CREATE:
            ok, retstring = self.create_img(query)
            return Reply(ReplyType.IMAGE_URL, retstring) if ok else Reply(ReplyType.ERROR, retstring)
        else:
            return Reply(ReplyType.ERROR, "Bot 不支持处理{}类型的消息".format(context.type))

    def reply_text(self, session, args=None, retry_count=0):
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key
            }
            
            # Session titles and prompt optimization call this without args.
            body = dict(args) if args else dict(self.args)
            body["messages"] = self._convert_messages_for_modelscope(session.messages)
            body["stream"] = False
            
            res = requests.post(
                "{}/chat/completions".format(self.base_url),
                headers=headers,
                json=body,
                timeout=120
            )
            
            if res.status_code == 200:
                response = res.json()
                choice = (response.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                usage = response.get("usage") or {}
                tool_calls = message.get("tool_calls")
                finish_reason = choice.get("finish_reason")
                if tool_calls and not finish_reason:
                    finish_reason = "tool_calls"
                return {
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                    "content": message.get("content") or "",
                    "tool_calls": tool_calls,
                    "finish_reason": finish_reason,
                }
            else:
                error = read_error_body(res)
                logger.error(
                    "[MODELSCOPE] chat failed, status_code={}, msg={}".format(
                        res.status_code,
                        error.get('message') if isinstance(error, dict) else error
                    )
                )
                
                result = {
                    "completion_tokens": 0,
                    "content": "提问太快啦，请休息一下再问我吧",
                    "error": True,
                    "status_code": res.status_code,
                }
                need_retry = False

                if res.status_code >= 500:
                    logger.warn("[MODELSCOPE] do retry, times={}".format(retry_count))
                    need_retry = retry_count < 2
                elif res.status_code == 401:
                    result["content"] = "授权失败，请检查 API Key 是否正确"
                elif res.status_code == 429:
                    result["content"] = "请求过于频繁，请稍后再试"
                    need_retry = retry_count < 2
                else:
                    need_retry = False
                
                if need_retry:
                    time.sleep(3)
                    return self.reply_text(session, args, retry_count + 1)
                else:
                    return result
                    
        except Exception as e:
            logger.exception(e)
            need_retry = retry_count < 2
            result = {
                "completion_tokens": 0,
                "content": "我现在有点累了，等会再来吧",
                "error": True,
                "status_code": 500,
            }
            if need_retry:
                return self.reply_text(session, args, retry_count + 1)
            else:
                return result

    def reply_text_stream(self, session, args=None):
        res = None
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key
            }
            
            body = dict(args) if args else dict(self.args)
            body["messages"] = self._convert_messages_for_modelscope(session.messages)
            body["stream"] = True
            # Without the usage trailer a successful reply looks like a
            # 0-token error to reply(); ask for it explicitly.
            body["stream_options"] = {"include_usage": True}

            res = requests.post(
                "{}/chat/completions".format(self.base_url),
                headers=headers,
                json=body,
                stream=True,
                timeout=120
            )
            if res.status_code == 200:
                content = ""
                total_tokens = completion_tokens = 0
                finish_reason = None
                
                last_data_at = time.monotonic()
                for line in res.iter_lines():
                    if not line:
                        continue
                    
                    decoded_line = line.decode('utf-8')
                    if decoded_line.startswith(':'):
                        if time.monotonic() - last_data_at > STREAM_KEEPALIVE_MAX_SECONDS:
                            logger.error(
                                f"[MODELSCOPE] Stream timeout: only keep-alive received for "
                                f"{STREAM_KEEPALIVE_MAX_SECONDS}s"
                            )
                            return {
                                "total_tokens": 0,
                                "completion_tokens": 0,
                                "content": f"请求超时：服务端 {STREAM_KEEPALIVE_MAX_SECONDS}s 内只返回 keep-alive 心跳，请稍后重试",
                                "error": True,
                                "status_code": 504,
                            }
                        continue
                    last_data_at = time.monotonic()
                    if not decoded_line.startswith("data: "):
                        continue
                    
                    data_str = decoded_line[6:]
                    if data_str.strip() == "[DONE]":
                        break
                    
                    try:
                        json_data = json.loads(data_str)

                        # A 200 stream can still carry a failure as a data chunk.
                        if isinstance(json_data, dict) and json_data.get("error"):
                            error = json_data["error"]
                            message = error.get("message", str(error)) if isinstance(error, dict) else str(error)
                            logger.error("[MODELSCOPE] stream error chunk: {}".format(message))
                            return {
                                "total_tokens": 0,
                                "completion_tokens": 0,
                                "content": "我现在有点累了，等会再来吧",
                                "error": True,
                                "status_code": 500,
                            }

                        usage = json_data.get("usage")
                        if isinstance(usage, dict):
                            total_tokens = usage.get("total_tokens", 0)
                            completion_tokens = usage.get("completion_tokens", 0)

                        # Usage-only chunks may carry an empty choices list.
                        choices = json_data.get("choices") or []
                        if not choices:
                            continue

                        delta = choices[0].get("delta", {})
                        if delta and delta.get("content"):
                            content += delta["content"]

                        choice = choices[0]
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                            
                    except json.JSONDecodeError:
                        continue

                if finish_reason is None and content:
                    finish_reason = "stop"
                
                return {
                    "total_tokens": total_tokens,
                    "completion_tokens": completion_tokens,
                    "content": content
                }
            else:
                error = read_error_body(res)
                logger.error(
                    "[MODELSCOPE] stream chat failed, status_code={}, msg={}".format(
                        res.status_code, error.get("message")
                    )
                )
                content = "提问太快啦，请休息一下再问我吧"
                if res.status_code == 401:
                    content = "授权失败，请检查 API Key 是否正确"
                elif res.status_code == 429:
                    content = "请求过于频繁，请稍后再试"
                return {
                    "total_tokens": 0,
                    "completion_tokens": 0,
                    "content": content,
                    "error": True,
                    "status_code": res.status_code,
                }

        except Exception as e:
            logger.exception(e)
            return {
                "total_tokens": 0,
                "completion_tokens": 0,
                "content": "我现在有点累了，等会再来吧",
                "error": True,
                "status_code": 500,
            }
        finally:
            if res is not None:
                res.close()

    def create_img(self, query):
        try:
            logger.info("[ModelScopeImage] image_query={}".format(query))
            image_model = conf().get("text_to_image")
            if not isinstance(image_model, str) or not image_model.strip():
                logger.error("[ModelScopeImage] text_to_image is not configured for ModelScope")
                return False, "ModelScope text_to_image is not configured"
            
            create_headers = {
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json; charset=utf-8",
                "X-ModelScope-Async-Mode": "true"
            }
            
            payload = {
                "model": image_model,
                "prompt": query,
                "n": 1,
            }
            
            logger.debug("[ModelScopeImage] model={}".format(payload["model"]))
            
            res = requests.post(
                "{}/images/generations".format(self.base_url),
                headers=create_headers,
                data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                timeout=120
            )
            
            logger.debug("[ModelScopeImage] create task status={}".format(res.status_code))
            logger.debug("[ModelScopeImage] create task response={}".format(res.text))
            
            if res.status_code != 200:
                logger.error("[ModelScopeImage] create task failed: {}".format(res.text))
                return False, "创建画图任务失败：{}".format(res.status_code)
            
            task_data = res.json()
            
            task_id = task_data.get("task_id")
            if not task_id:
                logger.error("[ModelScopeImage] No task_id in response: {}".format(task_data))
                return False, "创建画图任务失败：未返回 task_id"
            
            logger.info("[ModelScopeImage] task_id={}".format(task_id))
            
            max_wait_times = 60
            wait_interval = 5
            
            for i in range(max_wait_times):
                time.sleep(wait_interval)
                
                poll_headers = {
                    "Authorization": "Bearer " + self.api_key,
                    "X-ModelScope-Task-Type": "image_generation"
                }
                
                poll_url = "{}/tasks/{}".format(self.base_url, task_id)
                logger.debug("[ModelScopeImage] poll {} URL: {}".format(i+1, poll_url))
                
                task_res = requests.get(
                    poll_url,
                    headers=poll_headers,
                    timeout=30
                )
                
                logger.debug("[ModelScopeImage] poll {} status={}".format(i+1, task_res.status_code))
                logger.debug("[ModelScopeImage] poll response={}".format(task_res.text))
                
                if task_res.status_code != 200:
                    logger.error("[ModelScopeImage] poll task error: {}".format(task_res.text))
                    continue
                
                data = task_res.json()
                
                task_status = data.get("task_status")
                logger.debug("[ModelScopeImage] task_status={}".format(task_status))
                
                if task_status == "SUCCEED":
                    output_images = data.get("output_images", [])
                    if output_images and len(output_images) > 0:
                        image_url = output_images[0]
                        logger.info("[ModelScopeImage] image generated successfully: {}".format(image_url))
                        return True, image_url
                    else:
                        logger.error("[ModelScopeImage] No output_images in success response: {}".format(data))
                        return False, "画图成功但未返回图片 URL"
                        
                elif task_status == "FAILED":
                    error_msg = "未知错误"
                    if "errors" in data:
                        error_msg = data["errors"].get("message", "未知错误")
                    elif "message" in data:
                        error_msg = data["message"]
                    logger.error("[ModelScopeImage] task failed: {}".format(data))
                    return False, "画图任务失败：{}".format(error_msg)
                    
                elif task_status == "CANCELED":
                    logger.error("[ModelScopeImage] task canceled: {}".format(data))
                    return False, "画图任务已取消"
                    
                logger.debug("[ModelScopeImage] waiting for task to complete...")
            
            logger.error("[ModelScopeImage] task timeout after {} seconds".format(max_wait_times * wait_interval))
            return False, "画图超时，请稍后再试"
            
        except Exception as e:
            logger.error("[ModelScopeImage] error: {}".format(format(e)))
            return False, "画图出现问题，请休息一下再问我吧"

    # ==================== Agent Mode Support ====================

    @property
    def supports_vision(self):
        """Whether the configured chat model accepts image input."""
        return self.model_supports_vision(self.args.get("model"))

    @staticmethod
    def model_supports_vision(model_name):
        name = (model_name or "").lower()
        if not name:
            return False
        return name.startswith(MODELSCOPE_VISION_MODEL_PREFIXES)

    def call_vision(self, image_url: str, question: str,
                    model: Optional[str] = None,
                    max_tokens: int = 1000) -> dict:
        """Analyze an image using ModelScope's OpenAI-compatible chat API."""
        try:
            vision_model = model or self.args.get("model")
            payload = {
                "model": vision_model,
                "max_tokens": max_tokens,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }],
            }
            # Image understanding needs no reasoning pass; skip it on hybrid
            # thinking models to save tokens and latency.
            if self._is_thinking_model(vision_model):
                payload["enable_thinking"] = False
            headers = {
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
            }
            resp = requests.post(
                "{}/chat/completions".format(self.base_url),
                headers=headers,
                json=payload,
                timeout=180,
            )
            if resp.status_code != 200:
                message = resp.text[:300]
                logger.error("[MODELSCOPE] call_vision HTTP {}: {}".format(resp.status_code, message))
                return {"error": True, "message": "HTTP {}: {}".format(resp.status_code, message)}

            data = resp.json()
            if data.get("error"):
                error = data["error"]
                message = error.get("message", str(error)) if isinstance(error, dict) else str(error)
                return {"error": True, "message": message}

            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            usage = data.get("usage", {})
            return {
                "model": vision_model,
                "content": content,
                "usage": {
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                },
            }
        except Exception as e:
            logger.error("[MODELSCOPE] call_vision error: {}".format(e))
            return {"error": True, "message": str(e)}

    def _is_thinking_model(self, model_name):
        """
        Determine whether it is a thinking model.
        A thinking model requires: 1) enabling the enable_thinking parameter, and 2) using streaming responses.
        """
        if not model_name:
            return False
        model_name_lower = model_name.lower()
        if "thinking" in model_name_lower or "think" in model_name_lower:
            return True
        if model_name_lower.startswith((
            "qwen/qwen3.5-",
            "qwen/qwen3.8-",
            "qwen/qwen4-",
            "deepseek-ai/deepseek-v4-pro-0813",
            "deepseek-ai/deepseek-v4.1-flash-1017",
        )):
            return True
        return False

    def call_with_tools(self, messages, tools=None, stream=False, **kwargs):
        """
        Call ModelScope API with tool call support.
        Explicit IMAGE_CREATE requests are routed to image generation; ordinary
        messages are left to the model and its tool calls.
        """
        try:
            # Check the IMAGE_CREATE type from the cached context
            context = getattr(self, '_last_context', None)
            
            # If the context type is IMAGE_CREATE, directly call create_img
            if context and hasattr(context, 'type') and context.type == ContextType.IMAGE_CREATE:
                logger.info("[MODELSCOPE] IMAGE_CREATE context detected, calling create_img directly")
                query = getattr(context, 'content', '')
                if query:
                    ok, result = self.create_img(query)
                    if ok:
                        logger.info("[MODELSCOPE] Image generated: {}".format(result))
                        if stream:
                            return self._create_image_stream_response(result)
                        else:
                            return self._create_image_response(result)
                    else:
                        logger.error("[MODELSCOPE] Image generation failed: {}".format(result))
                        error_content = "画图失败：{}".format(result)
                        if stream:
                            return self._create_error_stream_response(error_content)
                        else:
                            return self._create_error_response(error_content)
            
            # Ordinary messages, including image URLs and vision requests, go
            # through the model so it can decide whether to call the vision tool.
            converted_messages = self._convert_messages_for_modelscope(messages)
            system_prompt = kwargs.get("system")
            if system_prompt:
                if not converted_messages or converted_messages[0].get("role") != "system":
                    converted_messages.insert(0, {
                        "role": "system",
                        "content": system_prompt,
                    })
                else:
                    converted_messages[0] = {
                        "role": "system",
                        "content": system_prompt,
                    }

            session_id = kwargs.get("session_id", "default_session")
            session = self.sessions.session_query("", session_id)
            session.messages = converted_messages

            model = kwargs.get("model") or self.args.get("model")
            max_tokens = kwargs.get("max_tokens")
            request_body = {
                "model": model,
                "messages": converted_messages,
                "temperature": kwargs.get("temperature", self.args.get("temperature")),
                "top_p": kwargs.get("top_p", self.args.get("top_p")),
                "stream": stream,
            }
            if max_tokens is not None:
                request_body["max_tokens"] = max_tokens
            if self._is_thinking_model(model):
                thinking = kwargs.get("thinking", {"type": "enabled"})
                thinking_enabled = thinking.get("type") == "enabled"
                request_body["enable_thinking"] = thinking_enabled
                if thinking_enabled:
                    reasoning_effort = kwargs.get("reasoning_effort")
                    if reasoning_effort:
                        request_body["reasoning_effort"] = reasoning_effort
                    elif kwargs.get("thinking_budget"):
                        # ModelScope rejects these two parameters together.
                        request_body["thinking_budget"] = kwargs["thinking_budget"]
            if tools:
                request_body["tools"] = self._convert_tools_to_openai_format(tools)
                request_body["tool_choice"] = "auto"

            logger.debug(
                "[MODELSCOPE] call_with_tools: model={}, tools={}, stream={}, enable_thinking={}".format(
                    request_body.get('model'),
                    len(tools) if tools else 0,
                    stream,
                    request_body.get('enable_thinking')
                )
            )
            
            if stream:
                return self._handle_stream_response(session, request_body)
            else:
                return self._handle_sync_response(session, request_body)
                
        except Exception as e:
            logger.error("[MODELSCOPE] call_with_tools error: {}".format(e))
            error_msg = "{}".format(e)
            if stream:
                def error_generator():
                    yield {"error": True, "message": error_msg, "status_code": 500}
                return error_generator()
            return {"error": True, "message": error_msg, "status_code": 500}

    def _handle_sync_response(self, session, args):
        result = self.reply_text(session, args)

        if result.get("error"):
            return {
                "error": True,
                "message": result.get("content", ""),
                "status_code": result.get("status_code", 500),
            }
        
        content = result.get("content", "")
        tool_calls = result.get("tool_calls")
        finish_reason = result.get("finish_reason")
        if tool_calls and not finish_reason:
            finish_reason = "tool_calls"
        
        return {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": tool_calls
                },
                # Pass the provider's verdict through: the agent reads
                # "length" as "cut off at the output limit" and a hard-coded
                # "stop" would make a truncated answer look complete.
                "finish_reason": finish_reason or "stop"
            }],
            "usage": {
                "prompt_tokens": result.get("prompt_tokens", 0),
                "completion_tokens": result.get("completion_tokens", 0),
                "total_tokens": result.get("total_tokens", 0)
            },
            "model": args.get("model", self.args.get("model"))
        }

    def _handle_stream_response(self, session, args):
        response = None
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key
            }
            
            body = args.copy()
            body["messages"] = self._convert_messages_for_modelscope(session.messages)
            body["stream"] = True
            # Ask for a trailing usage chunk so the agent can surface a real
            # prompt_tokens count for the context indicator.
            body["stream_options"] = {"include_usage": True}
            
            response = requests.post(
                "{}/chat/completions".format(self.base_url),
                headers=headers,
                json=body,
                stream=True,
                timeout=120
            )
            
            if response.status_code != 200:
                yield {"error": True, "message": response.text, "status_code": response.status_code}
                return
            
            current_tool_calls = {}
            finish_reason = None
            stream_usage = None  # Provider-reported token usage
            
            last_data_at = time.monotonic()
            for line in response.iter_lines():
                if not line:
                    continue
                
                line = line.decode("utf-8")
                if line.startswith(":"):
                    if time.monotonic() - last_data_at > STREAM_KEEPALIVE_MAX_SECONDS:
                        logger.error(
                            f"[MODELSCOPE] Stream timeout: only keep-alive received for "
                            f"{STREAM_KEEPALIVE_MAX_SECONDS}s"
                        )
                        yield {
                            "error": True,
                            "message": f"Stream timeout: only keep-alive received for {STREAM_KEEPALIVE_MAX_SECONDS}s",
                            "status_code": 504,
                        }
                        return
                    # Empty chunk lets the caller check for cancel while the server is queueing
                    yield {}
                    continue
                last_data_at = time.monotonic()

                if not line.startswith("data: "):
                    continue
                if line[6:].strip() == "[DONE]":
                    break
                
                try:
                    chunk = json.loads(line[6:])
                    
                    if chunk.get("error"):
                        yield {"error": True, "message": str(chunk["error"]), "status_code": 500}
                        return
                    
                    # The include_usage chunk carries usage with an empty choices
                    # list — capture it before the choices skip below drops it.
                    if isinstance(chunk.get("usage"), dict):
                        stream_usage = chunk["usage"]
                    
                    choices = chunk.get("choices")
                    if not choices or len(choices) == 0:
                        continue
                    
                    choice = choices[0]
                    if not choice:
                        continue
                    
                    # Read finish_reason before any branch below skips the
                    # chunk: providers often send it on an empty delta or on
                    # the last tool-call delta, and the final chunk must carry
                    # it so the agent can tell a cut-off reply from a full one.
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                    
                    delta = choice.get("delta")
                    if not delta:
                        continue
                    
                    if delta.get("reasoning_content"):
                        yield {
                            "choices": [{
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "reasoning_content": delta["reasoning_content"]
                                }
                            }]
                        }
                        continue
                    
                    tool_call_chunks = delta.get("tool_calls")
                    if tool_call_chunks:
                        cleaned_chunks = []
                        for tool_call_chunk in tool_call_chunks:
                            if not tool_call_chunk:
                                continue
                            
                            index = tool_call_chunk.get("index", 0)
                            func_info = tool_call_chunk.get("function") or {}
                            call_id = tool_call_chunk.get("id") or ""
                            
                            if index not in current_tool_calls:
                                # Only the first delta needs a fallback. A new ID and
                                # name on an argument fragment would start another call.
                                call_id = call_id or "call_{}".format(index)
                                current_tool_calls[index] = {
                                    "id": call_id,
                                    "name": func_info.get("name") or "",
                                    "arguments": ""
                                }
                                logger.debug("[MODELSCOPE] tool_call start: {}".format(func_info.get('name')))
                            
                            args_str = func_info.get("arguments")
                            if args_str:
                                current_tool_calls[index]["arguments"] += (
                                    args_str if isinstance(args_str, str) else str(args_str)
                                )
                            
                            cleaned_chunk = {
                                "index": index,
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": func_info.get("name") or "",
                                    "arguments": func_info.get("arguments") or ""
                                }
                            }
                            cleaned_chunks.append(cleaned_chunk)
                        
                        if cleaned_chunks:
                            yield {
                                "choices": [{
                                    "index": 0,
                                    "delta": {
                                        "role": "assistant",
                                        "tool_calls": cleaned_chunks
                                    }
                                }]
                            }
                        continue
                    
                    content = delta.get("content")
                    if content:
                        logger.debug("[MODELSCOPE] stream content: {}...".format(content[:50]))
                    
                    yield_chunk = {
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "role": delta.get("role"),
                                "content": content
                            }
                        }]
                    }
                    
                    if choice.get("finish_reason"):
                        yield_chunk["choices"][0]["finish_reason"] = finish_reason
                    
                    yield yield_chunk
                    
                except json.JSONDecodeError:
                    continue
                except Exception as e:
                    logger.error("[MODELSCOPE] chunk process error: {}".format(e))
                    continue
            
            logger.debug(
                "[MODELSCOPE] stream completed: has_tool_calls={}, finish_reason={}".format(
                    len(current_tool_calls) > 0,
                    finish_reason
                )
            )
            
            if current_tool_calls:
                logger.debug("[MODELSCOPE] tool_calls collected: {}".format(list(current_tool_calls.values())))
            
            final_chunk = {
                "choices": [{
                    "index": 0,
                    "delta": {},
                    "finish_reason": finish_reason or "stop"
                }]
            }
            if stream_usage is not None:
                final_chunk["usage"] = stream_usage
            yield final_chunk
            
        except Exception as e:
            logger.error("[MODELSCOPE] stream tool call error: {}".format(e))
            yield {"error": True, "message": "{}".format(e), "status_code": 500}
        finally:
            if response is not None:
                response.close()

    # ==================== Format Conversion ====================

    def _convert_messages_for_modelscope(self, messages):
        # ModelScope speaks the OpenAI protocol: tool calls must go back as
        # assistant tool_calls and role "tool" results, or the model loses the
        # link between a call and its result on the next agent step.
        return OpenAICompatibleBot._convert_messages_to_openai_format(self, messages)

    def _convert_tools_to_openai_format(self, tools):
        if not tools:
            return None
        converted = []
        for tool in tools:
            if "type" in tool and tool["type"] == "function":
                converted.append(tool)
            else:
                converted.append({
                    "type": "function",
                    "function": {
                        "name": tool.get("name"),
                        "description": tool.get("description"),
                        "parameters": tool.get("input_schema", {})
                    }
                })
        return converted

    def _create_image_response(self, image_url):
        return {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "已为您生成图片：{}".format(image_url),
                    "tool_calls": None
                },
                "finish_reason": "stop"
            }],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0
            },
            "model": self.args.get("model")
        }

    def _create_image_stream_response(self, image_url):
        content = "已为您生成图片：{}".format(image_url)
        yield {
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant"}
            }]
        }
        chunk_size = 10
        for i in range(0, len(content), chunk_size):
            chunk = content[i:i+chunk_size]
            yield {
                "choices": [{
                    "index": 0,
                    "delta": {"content": chunk}
                }]
            }
        yield {
            "choices": [{
                "index": 0,
                "delta": {},
                "finish_reason": "stop"
            }]
        }

    def _create_error_response(self, error_msg):
        return {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": error_msg,
                    "tool_calls": None
                },
                "finish_reason": "stop"
            }],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0
            },
            "model": self.args.get("model")
        }

    def _create_error_stream_response(self, error_msg):
        yield {
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant"}
            }]
        }
        chunk_size = 10
        for i in range(0, len(error_msg), chunk_size):
            chunk = error_msg[i:i+chunk_size]
            yield {
                "choices": [{
                    "index": 0,
                    "delta": {"content": chunk}
                }]
            }
        yield {
            "choices": [{
                "index": 0,
                "delta": {},
                "finish_reason": "stop"
            }]
        }
