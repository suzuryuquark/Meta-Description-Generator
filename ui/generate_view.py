import asyncio
import datetime
import uuid
from dataclasses import replace

import flet as ft

import ui_components
from models.generation import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OUTPUT_LANGUAGE,
    OUTPUT_LANGUAGES,
    GeminiModelInfo,
    description_length_requirements_text,
)
from models.generation_context import GenerationContext
from models.history import HistoryEntry
from services.error_service import user_error_message
from services.gemini_service import GeminiService
from services.operation_tracker import OperationTracker, tracked_callback, tracked_view
from services.storage_service import HistoryStorageError, SettingsStorageError, StorageService
from services.website_fetch_service import WebsiteFetchService


@tracked_view
class GenerateView(ft.Container):
    def __init__(
        self,
        page: ft.Page,
        storage: StorageService,
        error_service,
        gemini_service: GeminiService,
        website_fetch_service: WebsiteFetchService,
        show_status,
        show_error,
        load_history_cmd,
    ):
        super().__init__()
        self.page = page
        self.operations: OperationTracker | None = None
        self.storage = storage
        self.error_service = error_service
        self.gemini_service = gemini_service
        self.website_fetch_service = website_fetch_service
        self.show_status = show_status
        self.show_error = show_error
        self.load_history_cmd = load_history_cmd
        self.padding = 10
        self.expand = True

        self._is_generating = False
        self._template_load_revision = 0

        self.build_ui()

    def build_ui(self):
        # API Key
        self.api_key_input = ft.TextField(
            label="Gemini APIキー",
            password=True,
            can_reveal_password=True,
            width=400,
            border=ft.InputBorder.OUTLINE,
            filled=True,
        )
        self.save_key_btn = ft.IconButton(
            icon=ft.Icons.SAVE, tooltip="APIキー設定を保存", on_click=self.save_api_key_click
        )
        self.delete_key_btn = ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE,
            tooltip="保存済みAPIキーを削除",
            on_click=self.delete_api_key_click,
        )
        self.persist_api_key_checkbox = ft.Checkbox(
            label="APIキーをこのWindowsユーザー用に暗号化して保存",
            value=True,
        )
        self.api_key_security_note = ft.Text(
            "このアプリ専用のキーを使用し、Google AI StudioでGemini APIのみに制限して、"
            "利用量・請求アラートを設定してください。アラートは利用停止を保証しません。"
            "共用PCでは保存をオフにしてください。保存方法の変更は保存ボタンで反映されます。",
            size=12,
            color=ft.Colors.GREY_700,
        )

        self.model_dropdown = ft.Dropdown(
            label="使用するGeminiモデル",
            width=600,
            editable=True,
            enable_filter=True,
            enable_search=True,
            value=DEFAULT_GEMINI_MODEL,
            options=[
                ft.dropdown.Option(
                    key=DEFAULT_GEMINI_MODEL,
                    text=DEFAULT_GEMINI_MODEL,
                )
            ],
            helper_text="一覧から選択するか、モデルIDを直接入力できます",
            on_change=self.on_model_change,
        )
        self.refresh_models_btn = ft.IconButton(
            icon=ft.Icons.REFRESH,
            tooltip="利用可能なモデル一覧を更新",
            on_click=lambda e: self.page.run_task(self.refresh_models_click, e),
        )

        # Templates
        self.template_dropdown = ft.Dropdown(
            label="テンプレートを選択", width=300, options=[], on_change=self.on_template_change
        )

        # Instructions & Keywords
        self.global_instruction_input = ft.TextField(
            label="サイト共通の指示",
            multiline=True,
            min_lines=2,
            max_lines=3,
            width=800,
            border=ft.InputBorder.OUTLINE,
            filled=True,
        )
        self.target_keywords_input = ft.TextField(
            label="ターゲットキーワード (カンマ区切り)",
            width=800,
            border=ft.InputBorder.OUTLINE,
            filled=True,
        )
        self.output_language_dropdown = ft.Dropdown(
            label="出力言語",
            width=800,
            options=[ft.dropdown.Option(language) for language in OUTPUT_LANGUAGES],
            value=DEFAULT_OUTPUT_LANGUAGE,
        )
        self.description_length_note = ft.Text(
            description_length_requirements_text(),
            size=12,
            color=ft.Colors.GREY_700,
        )

        # URL Inputs
        self.domain_input = ft.TextField(
            label="ドメイン (https://...)", width=400, border=ft.InputBorder.OUTLINE, filled=True
        )
        self.path_input = ft.TextField(
            label="パス (/page/...)", width=700, border=ft.InputBorder.OUTLINE, filled=True
        )

        # Tone
        self.tone_dropdown = ft.Dropdown(
            label="トーン＆スタイル",
            width=800,
            options=[
                ft.dropdown.Option("SEO重視 (デフォルト)"),
                ft.dropdown.Option("プロフェッショナル (信頼感重視)"),
                ft.dropdown.Option("親しみやすい (カジュアル)"),
                ft.dropdown.Option("キャッチー (クリック誘発)"),
                ft.dropdown.Option("メリット強調 (ベネフィット前面)"),
            ],
            value="SEO重視 (デフォルト)",
        )

        self.generate_btn = ft.ElevatedButton(
            text="生成する",
            icon=ft.Icons.AUTO_AWESOME,
            bgcolor=ft.Colors.BLUE_600,
            color=ft.Colors.WHITE,
            on_click=lambda e: self.page.run_task(self.generate_descriptions_click, e),
        )

        self.results_column = ft.Column(spacing=10, scroll=ft.ScrollMode.AUTO)

        self.content = ft.Column(
            [
                ft.Text(
                    "WebサイトのURLから最適なdescriptionを3パターン提案します。",
                    size=16,
                    color=ft.Colors.GREY_700,
                ),
                ft.Divider(),
                ft.Row(
                    [self.api_key_input, self.save_key_btn, self.delete_key_btn],
                    alignment=ft.MainAxisAlignment.START,
                ),
                self.persist_api_key_checkbox,
                self.api_key_security_note,
                ft.Row(
                    [self.model_dropdown, self.refresh_models_btn],
                    alignment=ft.MainAxisAlignment.START,
                ),
                ft.Row(
                    [
                        self.template_dropdown,
                        ft.IconButton(
                            ft.Icons.ADD_BOX_OUTLINED,
                            tooltip="新規テンプレートとして保存",
                            on_click=self.new_template_click,
                        ),
                        ft.IconButton(
                            ft.Icons.SAVE,
                            tooltip="現在のテンプレートに上書き保存",
                            on_click=self.save_template_click,
                        ),
                        ft.IconButton(
                            ft.Icons.DELETE,
                            tooltip="選択中のテンプレートを削除",
                            on_click=self.delete_template_click,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.START,
                ),
                self.global_instruction_input,
                self.target_keywords_input,
                self.output_language_dropdown,
                self.description_length_note,
                ft.Row(
                    [self.domain_input, ft.Text("/", size=20), self.path_input],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.tone_dropdown,
                self.generate_btn,
                ft.Divider(),
                self.results_column,
            ],
            spacing=20,
            scroll=ft.ScrollMode.AUTO,
        )

    async def initialize(self) -> None:
        self.api_key_input.value = ""
        self.persist_api_key_checkbox.value = True
        try:
            self.persist_api_key_checkbox.value = (
                await self.storage.get_api_key_persistence_enabled()
            )
        except SettingsStorageError as exc:
            await self.show_error(str(exc))
        try:
            api_key = await self.storage.get_api_key() or ""
            self.api_key_input.value = api_key
            if api_key:
                self.persist_api_key_checkbox.value = True
        except SettingsStorageError as exc:
            await self.show_error(str(exc))
        saved_model = await self.storage.get_gemini_model()
        self.model_dropdown.value = saved_model
        try:
            cached_models = await self.storage.get_cached_gemini_models()
        except SettingsStorageError as exc:
            cached_models = []
            await self.show_error(str(exc))
        self.model_dropdown.options = self._model_options(cached_models, saved_model)

        # Other fields are cleared on startup as requested
        self._clear_inputs(include_instruction=True)

        await self.load_templates()
        self.template_dropdown.value = None  # Ensure unselected on start
        self.update()

    def _clear_inputs(self, include_instruction=True, include_output_language=True):
        if include_instruction:
            self.global_instruction_input.value = ""
        self.target_keywords_input.value = ""
        self.domain_input.value = ""
        self.path_input.value = ""
        self.tone_dropdown.value = "SEO重視 (デフォルト)"
        if include_output_language:
            self.output_language_dropdown.value = DEFAULT_OUTPUT_LANGUAGE
        self.results_column.controls.clear()

    async def load_templates(self):
        templates = await self.storage.get_templates()
        self.template_dropdown.options = [ft.dropdown.Option(name) for name in templates.keys()]
        # 現在選択されているテンプレートが存在しなくなった場合はクリアする
        if self.template_dropdown.value not in templates:
            self.template_dropdown.value = None
        self.update()

    async def on_template_change(self, e: ft.ControlEvent) -> None:
        self._template_load_revision += 1
        revision = self._template_load_revision
        name = e.control.value
        templates = await self.storage.get_templates()
        if revision != self._template_load_revision:
            return
        if name in templates:
            data = templates[name]
            if isinstance(data, str):
                data = {"instruction": data}
            if not isinstance(data, dict):
                await self.show_error(
                    "テンプレートの形式を確認できません。入力内容は変更していません"
                )
                return
            defaults = {
                "instruction": "",
                "keywords": "",
                "domain": "",
                "path": "",
                "tone": "SEO重視 (デフォルト)",
                "output_language": DEFAULT_OUTPUT_LANGUAGE,
            }
            restored = {
                key: data.get(key) if data.get(key) is not None else default
                for key, default in defaults.items()
            }
            if any(not isinstance(value, str) for value in restored.values()):
                await self.show_error(
                    "テンプレートの形式を確認できません。入力内容は変更していません"
                )
                return
            self.global_instruction_input.value = restored["instruction"]
            self.target_keywords_input.value = restored["keywords"]
            self.domain_input.value = restored["domain"]
            self.path_input.value = restored["path"]
            self.tone_dropdown.value = restored["tone"]
            language = restored["output_language"]
            self.output_language_dropdown.value = (
                language if language in OUTPUT_LANGUAGES else DEFAULT_OUTPUT_LANGUAGE
            )
            self.update()

    def _template_values(self) -> dict[str, str]:
        return {
            "instruction": self.global_instruction_input.value or "",
            "keywords": self.target_keywords_input.value or "",
            "domain": self.domain_input.value or "",
            "path": self.path_input.value or "",
            "tone": self.tone_dropdown.value or "SEO重視 (デフォルト)",
            "output_language": self.output_language_dropdown.value or DEFAULT_OUTPUT_LANGUAGE,
        }

    async def save_api_key_click(self, e: ft.ControlEvent | None) -> None:
        api_key = self.api_key_input.value or ""
        if not api_key.strip():
            await self.show_error("保存するAPIキーを入力してください")
            return
        try:
            if self.persist_api_key_checkbox.value:
                await self.storage.save_api_key(api_key)
                await self.storage.save_api_key_persistence_enabled(True)
                status = "APIキーをWindowsで暗号化して保存しました"
            else:
                await self.storage.delete_api_key()
                await self.storage.save_api_key_persistence_enabled(False)
                status = "APIキーは保存せず、このセッションだけで使用します"
            await self.storage.save_gemini_model(
                (self.model_dropdown.value or DEFAULT_GEMINI_MODEL).strip()
            )
        except SettingsStorageError as exc:
            await self.show_error(str(exc))
            return
        await self.show_status(status)

    async def delete_api_key_click(self, e: ft.ControlEvent | None) -> None:
        @tracked_callback(self)
        async def confirm_delete(_: ft.ControlEvent) -> None:
            try:
                await self.storage.delete_api_key()
                await self.storage.save_api_key_persistence_enabled(False)
            except SettingsStorageError as exc:
                await self.show_error(str(exc))
                return
            self.api_key_input.value = ""
            self.persist_api_key_checkbox.value = False
            self.page.close(dialog)
            self.update()
            await self.show_status("保存済みAPIキーを削除しました")

        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("保存済みAPIキーを削除しますか？"),
            content=ft.Text(
                "入力欄のキーも消去します。生成履歴や他の設定は削除しません。"
                "実行中の生成は、開始時に読み込んだキーで継続します。"
            ),
            actions=[
                ft.TextButton("キャンセル", on_click=lambda _: self.page.close(dialog)),
                ft.TextButton("削除", on_click=confirm_delete),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.open(dialog)

    async def on_model_change(self, e):
        model_name = (e.control.value or "").strip()
        if model_name:
            await self.storage.save_gemini_model(model_name)

    @staticmethod
    def _model_options(
        models: list[GeminiModelInfo], current_model: str
    ) -> list[ft.dropdown.Option]:
        options = [
            ft.dropdown.Option(key=model.model_id, text=model.option_label) for model in models
        ]
        if current_model not in {model.model_id for model in models}:
            options.insert(
                0,
                ft.dropdown.Option(
                    key=current_model,
                    text=f"{current_model} [現在の設定]",
                ),
            )
        return options

    async def refresh_models_click(self, e):
        api_key = (self.api_key_input.value or "").strip()
        if not api_key:
            return await self.show_error("モデル一覧の取得にはAPIキーが必要です")

        current_model = (self.model_dropdown.value or DEFAULT_GEMINI_MODEL).strip()
        self.refresh_models_btn.disabled = True
        await self.show_status("利用可能なGeminiモデルを取得中...")
        self.update()
        try:
            models = await asyncio.to_thread(self.gemini_service.list_models, api_key)
            await self.storage.save_cached_gemini_models(models)
            self.model_dropdown.options = self._model_options(models, current_model)
            self.model_dropdown.value = current_model
            await self.show_status(f"利用可能なモデルを{len(models)}件取得しました")
        except Exception as ex:
            await self.error_service.handle_exception(ex, "モデル一覧取得")
            await self.show_error(user_error_message(ex))
        finally:
            self.refresh_models_btn.disabled = False
            self.update()

    async def save_template_click(self, e: ft.ControlEvent) -> None:
        # Overwrite current selection
        name = self.template_dropdown.value
        if not name:
            await self.show_error(
                "上書きするテンプレートを選択してください。新規作成は '+' ボタンを使用してください。"
            )
            return

        saved_values = self._template_values()
        templates = await self.storage.get_templates()
        templates[name] = saved_values
        await self.storage.save_templates(templates)
        if self.template_dropdown.value == name and self._template_values() != saved_values:
            self.template_dropdown.value = None
            self.update()
        await self.show_status(f"テンプレート '{name}' を更新しました")

    async def new_template_click(self, e: ft.ControlEvent) -> None:
        @tracked_callback(self)
        async def confirm_save(e: ft.ControlEvent) -> None:
            name = (name_input.value or "").strip()
            if not name:
                return
            saved_values = self._template_values()
            templates = await self.storage.get_templates()
            if name in templates:
                # Basic name duplication check
                self.page.open(
                    ft.SnackBar(content=ft.Text("同じ名前のテンプレートが既に存在します。"))
                )
                return

            templates[name] = saved_values
            await self.storage.save_templates(templates)
            self.page.close(dialog)
            await self.load_templates()

            # Select the new template
            # Keep results and inputs. If the user edited while saving, do not label
            # those unsaved values as the newly saved template or overwrite them.
            self.template_dropdown.value = name if self._template_values() == saved_values else None

            self.update()
            await self.show_status(f"新規テンプレート '{name}' を作成しました")

        name_input = ft.TextField(label="新規テンプレート名", autofocus=True)
        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            title=ft.Text("新規テンプレートとして保存"),
            content=name_input,
            actions=[
                ft.TextButton("キャンセル", on_click=lambda _: self.page.close(dialog)),
                ft.ElevatedButton("作成", on_click=confirm_save),
            ],
        )
        self.page.open(dialog)

    async def delete_template_click(self, e):
        name = self.template_dropdown.value
        if not name:
            return await self.show_error("削除するテンプレートを選択してください。")

        @tracked_callback(self)
        async def confirm_delete(e):
            templates = await self.storage.get_templates()
            if name in templates:
                del templates[name]
                await self.storage.save_templates(templates)
                self.page.close(dialog)

                # Clear value first, then reload to ensure consistency
                self.template_dropdown.value = None
                await self.load_templates()

                # Clear all fields on delete
                self._clear_inputs(include_instruction=True)

                self.update()
                await self.show_status(f"テンプレート '{name}' を削除しました")

        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            title=ft.Text("テンプレートの削除"),
            content=ft.Text(f"テンプレート '{name}' を削除してもよろしいですか？"),
            actions=[
                ft.TextButton("キャンセル", on_click=lambda _: self.page.close(dialog)),
                ft.ElevatedButton(
                    "削除", on_click=confirm_delete, bgcolor=ft.Colors.RED, color=ft.Colors.WHITE
                ),
            ],
        )
        self.page.open(dialog)

    async def generate_descriptions_click(self, e: ft.ControlEvent) -> None:
        if self._is_generating:
            return
        self._is_generating = True
        self.generate_btn.disabled = True
        try:
            api_key = self.api_key_input.value or ""
            context = GenerationContext(
                request_id=uuid.uuid4().hex,
                domain=(self.domain_input.value or "").strip().rstrip("/"),
                path=(self.path_input.value or "").strip().lstrip("/"),
                model_name=(self.model_dropdown.value or "").strip(),
                instruction=self.global_instruction_input.value or "",
                keywords=self.target_keywords_input.value or "",
                tone=self.tone_dropdown.value or "",
                output_language=self.output_language_dropdown.value or DEFAULT_OUTPUT_LANGUAGE,
            )
            if not api_key or not context.model_name or not context.domain:
                await self.show_error("APIキー・使用モデル・ドメインを入力してください")
                return
            self.update()
            await self.storage.save_global_instruction(context.instruction)
            await self.storage.save_target_keywords(context.keywords)
            await self.storage.save_last_domain(context.domain)
            await self.storage.save_gemini_model(context.model_name)
            self.results_column.controls.clear()
            await self.show_status("Webサイトを解析中...")
            website_text = await asyncio.to_thread(
                self.website_fetch_service.fetch_text, context.url
            )
            context = replace(context, website_text=website_text)
            await self.show_status("AIが説明文を生成中...")
            suggestions = await asyncio.to_thread(
                self.gemini_service.generate_descriptions,
                api_key,
                context.model_name,
                context.website_text,
                context.instruction,
                context.keywords,
                tone=context.tone,
                output_language=context.output_language,
            )

            cards = []
            for item in suggestions:
                card = ui_components.create_result_card(
                    item,
                    context.domain,
                    context.path,
                    context.model_name,
                    self.copy_to_clipboard,
                    self.open_refine_dialog,
                    self.save_result_history_click,
                    context.output_language,
                )
                card.generation_context = context
                self.results_column.controls.append(card)
                cards.append(card)

            await self.save_to_history(cards)
            await self.load_history_cmd()
            await self.show_status("生成完了！")

        except Exception as ex:
            await self.error_service.handle_exception(ex, "通常生成")
            await self.show_error(user_error_message(ex))

        finally:
            self._is_generating = False
            self.generate_btn.disabled = False
            self.update()

    async def save_to_history(self, cards: list[ui_components.ResultCard]) -> None:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        await self.storage.append_history(
            [self._history_entry(card, timestamp, "生成結果") for card in cards]
        )

    async def save_result_history_click(self, e: ft.ControlEvent) -> None:
        card = e.control.data
        if not isinstance(card, ui_components.ResultCard):
            await self.show_error("保存対象の生成結果を特定できませんでした")
            return
        try:
            await self.persist_result_card(card)
        except HistoryStorageError as exc:
            await self.show_error(str(exc))
            return
        await self.load_history_cmd()
        await self.show_status("編集内容を履歴へ反映しました")

    async def persist_result_card(self, card: ui_components.ResultCard) -> None:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        updated_entry = self._history_entry(card, timestamp, "編集済み")
        updated_entry["updated_at"] = timestamp
        await self.storage.update_history_entry(updated_entry)

    @staticmethod
    def _history_entry(card: ui_components.ResultCard, timestamp: str, status: str) -> HistoryEntry:
        return {
            "id": card.history_id,
            "url": card.url,
            "timestamp": timestamp,
            "model": card.model_name,
            "status": status,
            "pattern": card.pattern,
            "title_tag": card.title_tag,
            "description": card.description,
            "output_language": card.output_language,
        }

    async def copy_to_clipboard(self, e):
        self.page.set_clipboard(e.control.data)
        self.page.open(ft.SnackBar(content=ft.Text("コピーしました！")))

    async def open_refine_dialog(self, e):
        target_card = e.control.data
        if not isinstance(target_card, ui_components.ResultCard):
            return await self.show_error("修正対象の生成結果を特定できませんでした")
        refine_input = ft.TextField(label="修正の指示", multiline=True, autofocus=True, filled=True)

        @tracked_callback(self)
        async def submit(e: ft.ControlEvent) -> None:
            if not refine_input.value:
                return
            self.page.close(dialog)
            await self.refine_result(target_card, refine_input.value)

        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            title=ft.Text("修正して再生成"),
            content=ft.Column(
                [
                    ft.Text(
                        "特定の要望（例：「もっと柔らかい表現に」「専門用語を増やして」等）を入力して、説明文を書き直します。"
                    ),
                    refine_input,
                ],
                tight=True,
                width=500,
            ),
            actions=[
                ft.TextButton("キャンセル", on_click=lambda _: self.page.close(dialog)),
                ft.ElevatedButton("再生成", on_click=submit),
            ],
        )
        self.page.open(dialog)

    async def refine_result(self, card: ui_components.ResultCard, instruction: str) -> None:
        if card.is_refining:
            return
        context = card.generation_context
        if context is None or card not in self.results_column.controls:
            await self.show_error(
                "この結果の生成条件を確認できません。通常生成からやり直してください"
            )
            return
        api_key = self.api_key_input.value or ""
        if not api_key or not instruction.strip():
            await self.show_error("APIキーと修正の指示を入力してください")
            return
        description = card.description
        card.is_refining = True
        try:
            await self.show_status("修正案を生成中...")
            refined = await asyncio.to_thread(
                self.gemini_service.refine_description,
                api_key,
                context.model_name,
                context.website_text,
                description,
                context.instruction,
                context.keywords,
                instruction,
                context.output_language,
            )
            if card not in self.results_column.controls or card.description != description:
                await self.show_error(
                    "結果が切り替わったか編集されたため、修正案は反映していません"
                )
                return
            card.set_description(refined)
            await self.persist_result_card(card)
            await self.load_history_cmd()
            await self.show_status("修正完了！")
        except Exception as ex:
            await self.error_service.handle_exception(ex, "修正生成")
            await self.show_error(user_error_message(ex))
        finally:
            card.is_refining = False
