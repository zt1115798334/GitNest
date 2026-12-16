import asyncio
from pathlib import Path
from threading import Lock
import flet as ft
from gitnest.database import initialize, repositories, save_repository, delete_repository, add_log, logs, create_upload_task, update_upload_task, upload_task_rows, get_upload_task, get_settings, set_setting
from gitnest.security import save_token, get_token, delete_token
from gitnest.services import test_repository, remote_images, download_one, download_all, upload_paths, compare_folders, cache_remote_thumbnails, UploadControl
from gitnest.image_cache import create_local_thumbnail
from gitnest.images import scan_images
from gitnest.config import CACHE_DIR
from gitnest import theme as T

UPLOAD_STATE_LABELS = {
    "queued": "排队中", "uploading": "正在上传", "uploaded": "成功",
    "skipped": "已跳过", "failed": "失败", "paused": "已暂停",
}
UPLOAD_STATE_COLORS = T.STATE_COLORS
TASK_STATE_LABELS = {
    "queued": "等待执行", "running": "正在执行", "paused": "已暂停",
    "completed": "已完成", "failed": "失败", "cancelled": "已取消",
}

class GitNestApp:
    def __init__(self, page: ft.Page):
        self.page=page
        self.page.title="GitNest"
        self.page.padding=0
        self.page.window.width=1360
        self.page.window.height=900
        self.page.theme_mode=ft.ThemeMode.LIGHT
        self.page.bgcolor=T.BASE
        self.page.theme=T.page_theme()
        self.selected_repo_id=None
        self.remote_items=[]
        self.local_files=[]
        self.local_mode='files'
        self.local_root=None
        self.file_picker=ft.FilePicker()
        self.page.services.append(self.file_picker)
        self.remote_subpath=ft.TextField(label='远程子目录（可选）', hint_text='例如：2026/旅行照片', width=260,on_change=self.save_preferences)
        self.upload_progress=ft.ProgressBar(value=0, width=320, visible=False)
        self.upload_details=ft.Text(selectable=True, size=12, color=T.TEXT_SECONDARY, visible=False)
        self.upload_queue_rows=[]
        self.queue_expanded=True
        self.queue_summary=ft.Text("上传任务队列",size=13,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY)
        self.queue_toggle=T.icon_button(T.Icon.EXPAND_LESS,"收起上传任务队列",self.toggle_upload_queue)
        self.queue_list=ft.Column(spacing=4,scroll=ft.ScrollMode.AUTO)
        self.queue_body=ft.Container(
            height=280,
            padding=ft.Padding(10,6,10,6),
            border=ft.Border.all(1,T.BORDER),
            border_radius=T.RADIUS_CONTROL,
            bgcolor=T.SURFACE_SOFT,
            content=self.queue_list,
            visible=True
        )
        self.queue_panel=ft.Column(spacing=6,controls=[
            ft.Row([self.queue_summary,ft.Container(expand=True),self.queue_toggle]),
            self.queue_body
        ],visible=False)
        self.active_upload_control=None
        self.active_task_id=None
        self.active_task_payload=None
        self.selected_saved_task_id=None
        self.pause_upload_button=T.secondary_button("暂停上传",T.Icon.PAUSE,self.pause_upload,disabled=True)
        self.resume_upload_button=T.secondary_button("继续上传",T.Icon.PLAY,self.resume_upload,disabled=True)
        self.cancel_upload_button=T.secondary_button("取消任务",T.Icon.CANCEL,self.cancel_upload,disabled=True)
        self.saved_tasks=ft.Column(spacing=6,scroll=ft.ScrollMode.AUTO)
        self.retry_failed_button=T.secondary_button("重试失败任务",T.Icon.REFRESH,self.retry_failed_uploads,visible=False)
        self.remote_cache={}
        self.local_card_controls={}
        self.local_upload_states={}
        self.remote_search=T.field("搜索图片名称或路径",prefix_icon=T.Icon.SEARCH,width=280,on_change=self.filter_remote_gallery)
        self.remote_type=ft.Dropdown(label="格式",width=130,value="all",options=[
            ft.DropdownOption("all","全部格式"),ft.DropdownOption("jpg","JPG"),ft.DropdownOption("png","PNG"),
            ft.DropdownOption("webp","WEBP"),ft.DropdownOption("gif","GIF"),ft.DropdownOption("other","其他")],
            on_select=self.filter_remote_gallery)
        self.remote_sort=ft.Dropdown(label="排序",width=150,value="name_asc",options=[
            ft.DropdownOption("name_asc","名称升序"),ft.DropdownOption("name_desc","名称降序"),
            ft.DropdownOption("size_desc","文件最大优先"),ft.DropdownOption("size_asc","文件最小优先")],
            on_select=self.filter_remote_gallery)
        self.remote_count=ft.Text(color=T.TEXT_SECONDARY,size=12)
        self.local_summary=ft.Text('尚未选择图片', color=T.TEXT_SECONDARY)
        self.local_empty=ft.Text('选择图片或目录后，这里会显示图片预览。',size=12,color=T.TEXT_MUTED)
        self.local_gallery=ft.Row(wrap=True, spacing=10, run_spacing=10, visible=False)
        self.local_load_more=T.text_button("加载更多",None,self.load_more_local_previews,visible=False)
        self.local_folder=T.field("上传 / 同步本地目录", expand=True)
        # This field lives inside a wrapping Row. Giving it a fixed width keeps the
        # wrap layout bounded; expand=True there is measured as an unbounded height.
        self.download_folder=T.field("远程图片下载到本地目录",width=360,read_only=True)
        self.download_conflict=ft.Dropdown(label="下载同名文件",width=180,value="skip",options=[
            ft.DropdownOption("skip","跳过本地文件"),ft.DropdownOption("rename","自动重命名"),
            ft.DropdownOption("overwrite","覆盖本地文件")],on_select=self.on_download_conflict_change)
        self.confirm_download_overwrite=ft.Checkbox(label="我确认覆盖本地同名文件",value=False,visible=False)
        self.download_workers=ft.Dropdown(label="下载并发",value="4",width=130,on_select=self.save_preferences,options=[
            ft.DropdownOption("1","1 线程"),ft.DropdownOption("2","2 线程"),
            ft.DropdownOption("3","3 线程"),ft.DropdownOption("4","4 线程"),
            ft.DropdownOption("6","6 线程"),ft.DropdownOption("8","8 线程")])
        self.status=ft.Text()
        self.repo_dropdown=ft.Dropdown(label="当前仓库", width=420, on_select=self.on_repo_change)
        # Use a plain wrapping Row of fixed-width cards. A native GridView / nested
        # scroll viewport adds another scroll extent, and cards must never expand.
        self.gallery=ft.Row(wrap=True, spacing=12, run_spacing=12)
        self.remote_empty=ft.Text('尚未读取远程图片。点击“读取远程图片”开始浏览。',size=12,color=T.TEXT_MUTED)
        # Keep a compact placeholder in the page. Expand it into the gallery only
        # after images have actually been fetched.
        self.remote_gallery_host=ft.Container(padding=8,content=self.remote_empty,visible=True)
        self.remote_gallery_loaded=False
        self.remote_card_images={}
        self.remote_page_size=100
        self.remote_shown=0
        self.remote_load_more=T.text_button("加载更多远程图片",None,self.load_more_remote_gallery,visible=False)
        self.remote_load_button=T.secondary_button("读取远程图片",T.Icon.REFRESH,self.load_remote)
        self.remote_loading_text=ft.Text("正在读取远程图片列表……",size=12,color=T.ORANGE_DARK)
        self.remote_loading=ft.Container(
            visible=False,padding=ft.Padding(14,12,14,12),bgcolor=T.ORANGE_SOFT,border_radius=T.RADIUS_CONTROL,
            content=ft.Row([ft.ProgressRing(width=20,height=20,stroke_width=3,color=T.ORANGE),
                            self.remote_loading_text],spacing=12))
        self.download_text=ft.Text("",size=12,color=T.TEXT_SECONDARY)
        self.download_bar=ft.ProgressBar(value=0,color=T.ORANGE,visible=False)
        self.download_progress=ft.Container(
            visible=False,padding=ft.Padding(14,12,14,12),bgcolor=T.SURFACE_SOFT,
            border=ft.Border.all(1,T.BORDER),border_radius=T.RADIUS_CONTROL,
            content=ft.Column(spacing=8,controls=[
                ft.Row([ft.Icon(T.Icon.DOWNLOAD,color=T.ORANGE,size=18),self.download_text],spacing=8),
                self.download_bar]))
        self.remote_card_states={}
        self.repo_form=self.build_repo_page()
        self.workspace=self.build_workspace()
        self.history=self.build_history()
        self.restore_preferences()
        self.body=ft.Container(expand=True,padding=28,bgcolor=T.BASE,content=self.workspace)
        self.navigation=ft.NavigationRail(selected_index=0,label_type=ft.NavigationRailLabelType.ALL,
            min_width=156,group_alignment=-0.9,bgcolor=T.SURFACE,
            indicator_color=T.ORANGE_SOFT,use_indicator=True,
            selected_label_text_style=ft.TextStyle(color=T.ORANGE_DARK,weight=ft.FontWeight.W_700,size=12),
            unselected_label_text_style=ft.TextStyle(color=T.TEXT_MUTED,size=12),
            destinations=[
                ft.NavigationRailDestination(icon=T.Icon.GRID,selected_icon=T.Icon.GRID_SELECTED,label="图片工作台"),
                ft.NavigationRailDestination(icon=T.Icon.SETTINGS,selected_icon=T.Icon.SETTINGS,label="仓库配置"),
                ft.NavigationRailDestination(icon=T.Icon.HISTORY,selected_icon=T.Icon.HISTORY,label="操作记录")],
            on_change=self.navigate)
        sidebar=ft.Container(width=184,bgcolor=T.SURFACE,padding=ft.Padding(12,22,12,16),
            content=ft.Column(expand=True,spacing=18,controls=[
                ft.Container(padding=ft.Padding(12,8,8,18),content=ft.Row(spacing=10,controls=[
                    ft.Container(width=38,height=38,border_radius=13,bgcolor=T.ORANGE,
                        alignment=ft.Alignment.CENTER,content=ft.Icon(T.Icon.PHOTO,color=T.TEXT_ON_ORANGE,size=21)),
                    ft.Column(spacing=0,controls=[
                        ft.Text("GitNest",size=19,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
                        ft.Text("IMAGE WORKSPACE",size=9,weight=ft.FontWeight.W_700,color=T.TEXT_MUTED)
                    ])
                ])),
                ft.Text("工作空间",size=10,weight=ft.FontWeight.W_700,color=T.TEXT_MUTED),
                ft.Container(expand=True,content=self.navigation),
                ft.Container(expand=True),
                ft.Divider(color=T.DIVIDER),
                ft.Container(padding=10,content=ft.Column(spacing=3,controls=[
                    ft.Text("GitNest Desktop",size=11,weight=ft.FontWeight.W_600,color=T.TEXT_SECONDARY),
                    ft.Text("图片仓库管理工具",size=10,color=T.TEXT_MUTED)
                ]))
            ]))
        self.page.add(ft.SafeArea(expand=True,content=ft.Row([
            sidebar,
            ft.VerticalDivider(width=1,color=T.BORDER),
            self.body
        ],spacing=0,expand=True)))
        self.refresh_repositories()
        self.refresh_saved_tasks()

    def build_repo_page(self):
        self.platform=T.dropdown("平台",[("github","GitHub"),("gitee","Gitee")],"github",160)
        self.owner=T.field("Owner / 用户名",width=220)
        self.repo=T.field("仓库名称",width=220)
        self.branch=T.field("分支（留空自动使用默认分支）",value="",hint_text="例如 main、master；留空自动检测",width=240)
        self.base_path=T.field("图片根目录",value="images",width=220)
        self.repo_name=T.field("显示名称",width=220)
        self.token=T.field("访问令牌（不会保存到普通配置文件）",password=True,can_reveal_password=True,expand=True)
        self.repo_message=ft.Text()
        self.repo_cards=ft.Column(spacing=8)
        return ft.Column(expand=True,scroll=ft.ScrollMode.AUTO,spacing=16,controls=[
            ft.Column(spacing=5,controls=[
                T.heading("仓库配置",30),
                T.subtitle("管理 GitHub 与 Gitee 仓库连接，访问令牌安全保存在系统凭据库。")
            ]),
            T.card(ft.Column(spacing=14,controls=[
            ft.Row([self.platform,self.owner,self.repo,self.branch],wrap=True),
            ft.Row([self.repo_name,self.base_path],wrap=True),self.token,
            ft.Row([T.primary_button("保存仓库",T.Icon.SAVE,self.save_repo),
                    T.secondary_button("测试连接",T.Icon.LINK,self.test_repo),
                    T.text_button("清空",None,self.clear_repo_form)],wrap=True),
            self.repo_message
                ])),
            T.card(ft.Column(spacing=12,controls=[
                    T.section_title("已配置仓库"),
                    self.repo_cards
                ]),padding=22)
        ])

    def build_workspace(self):
        self.conflict=T.dropdown("同名文件处理",[
            ("skip","跳过已存在文件"),("overwrite","覆盖远程文件"),
            ("rename","自动重命名")],"skip",220,on_select=self.on_conflict_change)
        self.commit_message=T.field("提交说明",value="GitNest image upload",width=280,on_change=self.save_preferences)
        self.upload_workers=T.dropdown("上传并发",[
            ("1","1 线程"),("2","2 线程"),("3","3 线程"),
            ("4","4 线程"),("5","5 线程")],"3",130,on_select=self.save_preferences)
        self.confirm_overwrite=ft.Checkbox(label="我确认覆盖远程同路径图片",value=False,visible=False)
        self.preview_text=ft.Text(selectable=True)
        self.sync_rows=[]
        self.sync_selected=set()
        self.sync_result_list=ft.Column(spacing=6,scroll=ft.ScrollMode.AUTO)
        self.sync_upload_button=T.primary_button("上传选中项",T.Icon.CLOUD_UPLOAD,self.sync_upload_selected,disabled=True)
        self.sync_download_button=T.secondary_button("下载选中项",T.Icon.DOWNLOAD,self.sync_download_selected,disabled=True)
        self.sync_selection_summary=ft.Text("尚未选择同步项目",size=12,color=T.TEXT_SECONDARY)
        self.status=ft.Text("选择仓库和本地图片，即可开始管理",color=T.TEXT_SECONDARY)
        self.upload_button=T.primary_button("上传所选图片",T.Icon.CLOUD_UPLOAD,self.upload_selected,disabled=True)
        self.folder_upload_button=T.secondary_button("上传整个目录",T.Icon.FOLDER,self.upload_local,disabled=True)

        self.local_section=T.card(ft.Column(spacing=14,controls=[
            ft.Row([ft.Column([
                T.section_title("本地图片"),
                T.subtitle("支持多选图片或扫描整个目录；上传前可预览和移除文件。")
            ],expand=True),self.local_summary]),
            ft.Row([
                T.secondary_button("选择图片",T.Icon.ADD_IMAGE,self.pick_files),
                T.secondary_button("选择目录",T.Icon.FOLDER,self.pick_folder),
                T.text_button("清空选择",T.Icon.CLOSE,self.clear_local_selection),
                self.upload_button,self.folder_upload_button,self.upload_progress
            ],wrap=True,spacing=8),
            self.local_folder,self.local_empty,self.local_gallery,self.local_load_more
        ]))

        self.upload_settings_panel=T.card(ft.Column(spacing=14,controls=[
            T.section_title("上传设置"),
            T.subtitle("设置远程目录、文件冲突规则、提交说明和上传并发。"),
            ft.Row([self.remote_subpath,self.conflict,self.commit_message,self.upload_workers],wrap=True,spacing=10),
            self.confirm_overwrite
        ]))

        self.remote_section=T.card(ft.Column(spacing=14,controls=[
                # Never put an expanded child in a wrapping Row: Flet measures it
                # with an unbounded height (~100000 px) and the page grows a huge
                # gray scroll area. Group the actions and use space-between so the
                # buttons still sit on the right while narrow windows can wrap.
                ft.Row([
                    ft.Column(spacing=4,controls=[
                        T.section_title("远程图片库"),
                        T.subtitle("浏览仓库中的图片，支持搜索、格式筛选、排序、预览和下载。")
                    ]),
                    ft.Row(spacing=8,controls=[
                        self.remote_load_button,
                        T.secondary_button("批量下载",T.Icon.DOWNLOAD,self.download_remote_all)
                    ])
                ],wrap=True,alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,run_spacing=10),
                ft.Row([self.download_folder,T.secondary_button("选择下载目录",T.Icon.FOLDER,self.pick_download_folder),self.download_conflict,self.download_workers],wrap=True,spacing=8),
                self.confirm_download_overwrite,
                ft.Row([self.remote_search,self.remote_type,self.remote_sort,self.remote_count],wrap=True,spacing=10),
                self.remote_loading,
                self.download_progress,
                self.remote_gallery_host,
                self.remote_load_more
        ]))

        self.sync_panel=T.card(ft.Column(spacing=14,controls=[
            T.section_title("同步差异"),
            T.subtitle("按文件内容 SHA-256 比较本地和远程图片，不会自动删除任何文件。"),
            ft.Row([T.secondary_button("比较本地与远程内容",T.Icon.COMPARE,self.sync_preview),
                self.sync_upload_button,self.sync_download_button],wrap=True,spacing=8),
            self.sync_selection_summary,
            ft.Container(height=430,content=self.sync_result_list,border=ft.Border.all(1,T.BORDER),border_radius=T.RADIUS_CONTROL,padding=8,bgcolor=T.SURFACE_SOFT),
            self.preview_text
        ]))

        self.task_panel=T.card(ft.Column(spacing=14,controls=[
            ft.Row([T.section_title("任务中心",20),
                ft.Container(expand=True),ft.Text("独立查看任务状态与处理进度",size=11,color=T.TEXT_MUTED)]),
            self.status,
            self.queue_panel,
            ft.Row([self.pause_upload_button,self.resume_upload_button,self.cancel_upload_button],wrap=True,spacing=8),
            self.retry_failed_button,self.upload_details,
            ft.Divider(color=T.DIVIDER),
            ft.Text("历史上传任务",size=14,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
            ft.Container(height=520,content=self.saved_tasks,bgcolor=T.SURFACE_SOFT,padding=12,border_radius=T.RADIUS_CONTROL)
        ]))

        self.workspace_title=ft.Row([
            ft.Column([T.heading("图片工作台"),
                T.subtitle("将本地图片、任务、远程图片和同步差异分区管理。")],expand=True,spacing=4),
            self.repo_dropdown,T.icon_button(T.Icon.REFRESH,"刷新仓库列表",self.refresh_repositories)
        ],vertical_alignment=ft.CrossAxisAlignment.CENTER)

        self.workspace_nav=ft.Row(spacing=8,scroll=ft.ScrollMode.AUTO,controls=[
            T.secondary_button("本地上传",T.Icon.ADD_IMAGE,lambda e:self.show_workspace_section("local")),
            T.secondary_button("任务中心",T.Icon.TASK,lambda e:self.show_workspace_section("tasks")),
            T.secondary_button("远程图片库",T.Icon.CLOUD,lambda e:self.show_workspace_section("remote")),
            T.secondary_button("同步差异",T.Icon.COMPARE,lambda e:self.show_workspace_section("sync"))
        ])
        self.workspace_content=ft.Container(expand=True,content=self._workspace_scroll([
            self.local_section,self.upload_settings_panel
        ]))
        self._workspace_sections={
            "local":[self.local_section,self.upload_settings_panel],
            "tasks":[self.task_panel],
            "remote":[self.remote_section],
            "sync":[self.sync_panel]
        }
        self._workspace_active="local"
        return ft.Column(expand=True,spacing=12,controls=[
            self.workspace_title,self.workspace_nav,self.workspace_content
        ])

    def _workspace_scroll(self, controls):
        """Every workspace section owns the available height and its own scroll area."""
        return ft.Column(expand=True,scroll=ft.ScrollMode.AUTO,spacing=14,controls=controls)

    def show_workspace_section(self, section):
        if section not in self._workspace_sections:
            return
        self._workspace_active=section
        # Use exactly one scroll viewport for every workspace section. Keep section
        # content non-scrollable, and keep every child of a wrapping Row at a fixed
        # width: an expanded child is measured with an unbounded height and creates
        # a huge gray scroll area that users have to drag through.
        self.workspace_content.content=self._workspace_scroll(self._workspace_sections[section])
        self.page.update()

    def on_download_conflict_change(self,e):
        self.confirm_download_overwrite.visible=self.download_conflict.value=="overwrite"
        self.save_preferences()
        if not self.confirm_download_overwrite.visible:
            self.confirm_download_overwrite.value=False
        self.page.update()

    async def pick_download_folder(self,e=None):
        try:
            selected=await self.file_picker.get_directory_path(dialog_title="选择远程图片保存目录")
            if selected:
                self.download_folder.value=selected
                self.save_preferences()
                self.status.value=f"下载目录已设置：{selected}"
                self.page.update()
        except Exception as ex:
            self.status.value=f"选择下载目录失败：{ex}"
            self.page.update()

    def on_conflict_change(self,e):
        self.confirm_overwrite.visible=self.conflict.value=="overwrite"
        self.save_preferences()
        if not self.confirm_overwrite.visible:
            self.confirm_overwrite.value=False
        self.page.update()

    def build_history(self):
        self.history_rows=ft.Column(spacing=6)
        return ft.Column(expand=True,scroll=ft.ScrollMode.AUTO,spacing=16,controls=[
            ft.Row([ft.Column([T.heading("操作记录",30),
                T.subtitle("查看图片上传、下载和仓库操作的执行结果。")],spacing=5),
                ft.Container(expand=True),T.secondary_button("刷新记录",T.Icon.REFRESH,self.refresh_history)]),
            T.card(self.history_rows)
        ])

    def navigate(self,e):
        index=e.control.selected_index
        self.body.content=[self.workspace,self.repo_form,self.history][index]
        if index==1:self.refresh_repo_cards()
        if index==2:self.refresh_history()
        self.page.update()


    def restore_preferences(self):
        """Restore non-secret desktop preferences saved in SQLite."""
        try:
            values=get_settings()
            controls=(
                ("download_folder",self.download_folder),
                ("download_conflict",self.download_conflict),
                ("download_workers",self.download_workers),
                ("upload_conflict",self.conflict),
                ("upload_workers",self.upload_workers),
                ("commit_message",self.commit_message),
                ("remote_subpath",self.remote_subpath),
            )
            for key,control in controls:
                if key in values:
                    control.value=values[key]
            self.confirm_download_overwrite.visible=self.download_conflict.value=="overwrite"
            self.confirm_overwrite.visible=self.conflict.value=="overwrite"
        except Exception as ex:
            self.status.value=f"设置读取失败，已使用默认设置：{ex}"

    def save_preferences(self,e=None):
        controls=(
            ("download_folder",self.download_folder),
            ("download_conflict",self.download_conflict),
            ("download_workers",self.download_workers),
            ("upload_conflict",self.conflict),
            ("upload_workers",self.upload_workers),
            ("commit_message",self.commit_message),
            ("remote_subpath",self.remote_subpath),
        )
        try:
            for key,control in controls:
                if control.value is not None:
                    set_setting(key,control.value)
        except Exception as ex:
            self.status.value=f"设置保存失败：{ex}"

    def current_repo(self):
        rid=self.repo_dropdown.value
        if not rid: raise ValueError("请先配置并选择仓库")
        return next((r for r in repositories() if str(r["id"])==str(rid)),None) or (_ for _ in ()).throw(ValueError("仓库配置不存在"))

    def token_for(self,repo):
        token=get_token(repo)
        if not token: raise ValueError("系统凭据库中没有该仓库的 Token，请重新保存 Token")
        return token

    def refresh_repositories(self,e=None):
        rows=repositories()
        self.repo_dropdown.options=[ft.DropdownOption(str(r["id"]),f'{r["name"]} · {r["platform"]}') for r in rows]
        if rows and not any(str(r["id"])==str(self.repo_dropdown.value) for r in rows): self.repo_dropdown.value=str(rows[0]["id"])
        if self.page: self.page.update()
        self.refresh_repo_cards()

    def on_repo_change(self,e):
        self.remote_items=[]
        self.remote_cache={}
        self.gallery.controls.clear()
        self.remote_card_images={}
        self.remote_card_states={}
        self.remote_shown=0
        self.remote_load_more.visible=False
        self.remote_gallery_loaded=False
        self.remote_gallery_host.visible=True
        self.remote_gallery_host.content=self.remote_empty
        self.remote_empty.value="尚未读取远程图片。点击“读取远程图片”开始浏览。"
        self.remote_count.value=""
        self.sync_rows=[]
        self.sync_selected=set()
        self.sync_result_list.controls.clear()
        self.preview_text.value=""
        self.status.value="已切换仓库，请重新读取远程图片"
        self.page.update()

    def form_data(self):
        owner=(self.owner.value or "").strip(); repo=(self.repo.value or "").strip()
        if not owner or not repo: raise ValueError("Owner 和仓库名称不能为空")
        branch=(self.branch.value or "").strip(); base=(self.base_path.value or "images").strip("/")
        if any(x in (".","..") for x in base.split("/")): raise ValueError("图片目录包含非法路径")
        return {"name":(self.repo_name.value or f"{owner}/{repo}").strip(),"platform":self.platform.value,
                "owner":owner,"repo":repo,"branch":branch,"base_path":base}

    def save_repo(self,e):
        try:
            data=self.form_data(); row=save_repository(data)
            if self.token.value.strip(): save_token(row,self.token.value.strip())
            self.token.value=""; self.repo_message.value="仓库配置已保存"
            self.refresh_repositories()
        except Exception as ex:self.repo_message.value=f"保存失败：{ex}"
        self.page.update()

    def test_repo(self,e):
        try:
            data=self.form_data(); token=self.token.value.strip()
            if not token: raise ValueError("测试连接前请填写 Token")
            test_repository(data,token); self.repo_message.value="连接成功：仓库和分支均可访问"
        except Exception as ex:self.repo_message.value=f"连接失败：{ex}"
        self.page.update()

    def clear_repo_form(self,e):
        for field in (self.owner,self.repo,self.repo_name,self.token):field.value=""
        self.repo_message.value="";self.page.update()

    def refresh_repo_cards(self):
        if not hasattr(self,"repo_cards"):return
        self.repo_cards.controls=[]
        for r in repositories():
            self.repo_cards.controls.append(T.card(ft.Row([
                ft.Column([ft.Text(r["name"],weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
                           ft.Text(f'{r["platform"]} · {r["owner"]}/{r["repo"]} · {r["branch"]} · {r["base_path"]}',size=12,color=T.TEXT_SECONDARY)],expand=True),
                T.secondary_button("删除配置",T.Icon.DELETE,lambda e,row=r:self.confirm_remove_repo(row))]),padding=14,radius=T.RADIUS_CONTROL))
        if self.page:self.page.update()

    def confirm_remove_repo(self,row):
        dialog=ft.AlertDialog(
            modal=True,
            title=ft.Text("删除仓库配置？"),
            content=ft.Text(
                f"确定删除“{row['name']}”吗？关联的历史任务和操作记录会保留，但该仓库的访问凭据也会被删除。"
            ),
            actions=[
                T.text_button("取消",None,lambda e:self.page.pop_dialog()),
                T.primary_button("确认删除",T.Icon.DELETE,lambda e:self.remove_repo(row)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self.page.show_dialog(dialog)

    def remove_repo(self,row):
        self.page.pop_dialog()
        delete_repository(row["id"]);delete_token(row);self.refresh_repositories()
        self.status.value=f"已删除仓库配置：{row['name']}"
        self.page.update()

    async def pick_files(self,e=None):
        try:
            files=await self.file_picker.pick_files(
                dialog_title="选择要上传的图片",
                allow_multiple=True,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["jpg","jpeg","png","gif","webp","bmp","tif","tiff","avif"],
            )
            if not files:
                return
            paths=[Path(item.path) for item in files if item.path]
            if not paths:
                raise ValueError("文件选择器没有返回本地文件路径")
            self.local_mode="files"
            self.local_root=None
            self.local_folder.value=""
            await self.set_local_files(paths)
        except Exception as ex:
            self.status.value=f"选择图片失败：{ex}"
            self.page.update()

    async def set_local_files(self,paths,preserve_states=False):
        unique=[]
        seen=set()
        for value in paths:
            path=Path(value).expanduser().resolve()
            if path.is_file() and path not in seen:
                unique.append(path);seen.add(path)
        self._local_preview_generation=getattr(self,"_local_preview_generation",0)+1
        self.local_card_controls={}
        if not preserve_states:
            self.local_upload_states={}
        self.local_files=unique
        self._local_preview_errors=[]
        self._local_preview_next=0
        self._local_preview_page_size=100
        self.local_gallery.visible=bool(unique)
        self.local_empty.visible=not bool(unique)
        self.local_gallery.controls=[]
        self.upload_button.disabled=not unique
        self.folder_upload_button.disabled=not (self.local_mode=="folder" and unique)
        self.local_summary.value=f"已选择 {len(unique)} 张图片"
        self.local_load_more.visible=False
        self.local_load_more.disabled=False
        self.page.update()
        await self.load_more_local_previews()

    def build_local_preview_card(self,path,thumbnail=None,error=None):
        key=str(path.resolve())
        card_width=210
        image_width=card_width-20  # card padding on both sides
        image_height=140
        if thumbnail:
            preview=ft.Image(src=str(thumbnail),width=image_width,height=image_height,
                             fit=ft.BoxFit.COVER)
        else:
            preview=ft.Icon(T.Icon.BROKEN_IMAGE,color=T.STATE_COLORS["failed"],size=36)
        details=ft.Text(f"{path.stat().st_size:,} bytes",size=10,color=T.TEXT_SECONDARY,
                        max_lines=2,overflow=ft.TextOverflow.ELLIPSIS)
        if error:
            details.value=f"预览失败：{error}"
            details.color=T.STATE_COLORS["failed"]
        # Translucent overlay with a spinner directly on the selected picture.
        badge=ft.Container(
            width=image_width,height=image_height,alignment=ft.Alignment.CENTER,visible=False,
            bgcolor=ft.Colors.with_opacity(0.5,ft.Colors.BLACK),
            content=ft.Column(spacing=4,horizontal_alignment=ft.CrossAxisAlignment.CENTER,controls=[
                ft.ProgressRing(width=26,height=26,stroke_width=3,color=ft.Colors.WHITE),
                ft.Text("上传中",size=10,color=ft.Colors.WHITE),
            ]))
        # Fixed width keeps the progress bar bounded inside a wrapping Row.
        progress=ft.ProgressBar(value=None,height=4,width=image_width,visible=False)
        async def retry_clicked(e, p=path):
            await self.retry_single_file(p)
        retry_button=T.icon_button(T.Icon.REFRESH,"重试上传这张图片",
            retry_clicked,visible=False)
        card=T.card(ft.Column(spacing=6,controls=[
            ft.Container(width=image_width,height=image_height,alignment=ft.Alignment.CENTER,
                border_radius=T.RADIUS_CONTROL,clip_behavior=ft.ClipBehavior.HARD_EDGE,
                bgcolor=T.SURFACE_SOFT,content=ft.Stack(alignment=ft.Alignment.CENTER,
                    controls=[preview,badge])),
            ft.Text(path.name,size=12,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY,
                    max_lines=1,overflow=ft.TextOverflow.ELLIPSIS),
            details,
            progress,
            ft.Row([retry_button,T.icon_button(T.Icon.CLOSE,"从上传列表移除",
                lambda e,p=path:self.remove_local_file(p))],alignment=ft.MainAxisAlignment.END)
        ]),width=card_width,padding=10,radius=T.RADIUS_CONTROL)
        self.local_card_controls[key]={"card":card,"details":details,"progress":progress,
                                       "badge":badge,"retry":retry_button}
        state=self.local_upload_states.get(key)
        if state:
            self._apply_local_card_state(key,state["state"],state.get("message",""))
        return card

    def _apply_local_card_state(self,key,state,message=""):
        controls=self.local_card_controls.get(key)
        if controls is None:
            return
        self.local_upload_states[key]={"state":state,"message":message}
        label=UPLOAD_STATE_LABELS.get(state,state)
        color=UPLOAD_STATE_COLORS.get(state,T.STATE_COLORS["queued"])
        details=controls["details"]
        details.value=f"{label}：{message}" if message else label
        details.color=color
        details.max_lines=2
        progress=controls["progress"]
        progress.visible=True
        progress.color=color
        progress.value=None if state=="uploading" else (0 if state in {"queued","paused"} else 1)
        controls["badge"].visible=state=="uploading"
        controls["retry"].visible=state=="failed"
        controls["card"].border=ft.Border.all(1,color)

    async def load_more_local_previews(self,e=None):
        generation=getattr(self,"_local_preview_generation",0)
        start=self._local_preview_next
        end=min(start+self._local_preview_page_size,len(self.local_files))
        if start>=end:
            self.local_load_more.visible=False
            self.page.update()
            return
        self.local_load_more.disabled=True
        self.status.value=f"正在生成预览：{start+1}-{end} / {len(self.local_files)}"
        self.page.update()
        semaphore=asyncio.Semaphore(6)
        async def make_preview(path):
            async with semaphore:
                try:
                    return await asyncio.to_thread(
                        create_local_thumbnail,path,str(CACHE_DIR/"local")
                    )
                except Exception as exc:
                    return exc
        paths=self.local_files[start:end]
        results=await asyncio.gather(*(make_preview(path) for path in paths))
        if generation!=getattr(self,"_local_preview_generation",0):
            return
        for offset,(path,result) in enumerate(zip(paths,results),start=0):
            if isinstance(result,Exception):
                self._local_preview_errors.append(f"{path.name}: {result}")
                card=self.build_local_preview_card(path,error=str(result))
            else:
                card=self.build_local_preview_card(path,thumbnail=result)
            self.local_gallery.controls.append(card)
            if (offset+1)%20==0:
                self.page.update()
        self._local_preview_next=end
        self.local_load_more.visible=end<len(self.local_files)
        self.local_load_more.disabled=False
        self.local_load_more.text=f"加载更多（已显示 {end}/{len(self.local_files)}）" if end<len(self.local_files) else "已全部显示"
        self.status.value=f"本地图片已加入队列：{len(self.local_files)} 张；已显示预览 {end} 张"
        if self._local_preview_errors:
            self.status.value+=f"；其中 {len(self._local_preview_errors)} 张预览失败，但仍可尝试上传"
        self.page.update()

    def remove_local_file(self,path):
        self.local_files=[item for item in self.local_files if item!=path]
        self.local_upload_states.pop(str(path.resolve()),None)
        self.local_summary.value=f"已选择 {len(self.local_files)} 张图片"
        self.local_gallery.controls=[]
        self.page.update()
        async def redraw():
            await self.set_local_files(self.local_files,preserve_states=True)
        self.page.run_task(redraw)

    def clear_local_selection(self,e=None):
        self._local_preview_generation=getattr(self,"_local_preview_generation",0)+1
        self.local_card_controls={}
        self.local_upload_states={}
        self.local_files=[]
        self.local_gallery.visible=False
        self.local_empty.visible=True
        self.local_mode="files"
        self.local_root=None
        self.local_folder.value=""
        self.local_gallery.controls.clear()
        self.local_load_more.visible=False
        self.local_load_more.disabled=False
        self.local_summary.value="尚未选择图片"
        self.upload_details.value=""
        self.upload_button.disabled=True
        self.folder_upload_button.disabled=True
        self.status.value="已清空本地图片选择"
        self.page.update()

    async def upload_selected(self,e=None):
        try:
            if not self.local_files:
                raise ValueError("请先选择图片或目录")
            repo=self.current_repo()
            if self.conflict.value=="overwrite" and not self.confirm_overwrite.value:
                raise ValueError("覆盖模式会替换远程同路径文件，请先勾选覆盖确认")
            if self.local_mode=="files":
                names=[p.name.casefold() for p in self.local_files]
                if len(names)!=len(set(names)):
                    raise ValueError("所选文件中存在同名图片。请分批选择，或改为选择目录以保留子目录结构")
            payload={
                "repository_id":repo["id"],
                "paths":[str(p) for p in self.local_files],
                "relative_to":str(self.local_root) if self.local_mode=="folder" and self.local_root else None,
                "conflict":self.conflict.value,
                "commit_message":self.commit_message.value or "GitNest image upload",
                "remote_subpath":self.remote_subpath.value or "",
                "max_workers":int(self.upload_workers.value or "3"),
                "completed":{},
                "file_signatures":{
                    str(p.resolve()):{"size":p.stat().st_size,"mtime_ns":p.stat().st_mtime_ns}
                    for p in self.local_files
                }
            }
            self.save_preferences()
            task_id=create_upload_task(repo["id"],payload)
            self.active_task_id=task_id
            await self.execute_upload_task(task_id,payload,repo)

        except Exception as ex:
            self.status.value=f"上传失败：{ex}"
            self.page.update()

    async def execute_upload_task(self,task_id,payload,repo):
        if self.active_upload_control is not None:
            self.status.value="当前已有上传任务正在运行，请先完成或取消当前任务"
            self.page.update()
            return
        paths=[Path(p) for p in payload.get("paths",[])]
        completed=payload.setdefault("completed",{})
        remaining=[p for p in paths if completed.get(str(p),{}).get("state") not in {"uploaded","skipped"}]
        if not remaining:
            update_upload_task(task_id,payload=payload,status="completed",summary="所有图片均已处理")
            self.refresh_saved_tasks()
            self.status.value="任务已完成，没有待上传文件"
            self.page.update()
            return
        self.active_task_id=task_id
        self.active_task_payload=payload
        self.active_upload_control=UploadControl()
        self.selected_saved_task_id=None
        self.upload_queue_rows=[
            {"path":str(p),"state":completed.get(str(p),{}).get("state","queued"),
             "message":completed.get(str(p),{}).get("message","等待上传")} for p in paths
        ]
        self.upload_button.disabled=True
        self.folder_upload_button.disabled=True
        self.upload_progress.visible=True
        self.upload_progress.value=0
        self.retry_failed_button.visible=False
        self.pause_upload_button.disabled=False
        self.resume_upload_button.disabled=True
        self.cancel_upload_button.disabled=False
        self.status.value=f"任务 #{task_id} 正在上传，剩余 {len(remaining)} 张"
        update_upload_task(task_id,payload=payload,status="running",summary=f"正在上传，剩余 {len(remaining)} 张")
        self.refresh_upload_queue()
        self.refresh_saved_tasks()
        for row in self.upload_queue_rows:
            self._apply_local_card_state(
                str(Path(row["path"]).resolve()), row["state"], row["message"]
            )
        loop=asyncio.get_running_loop()
        control=self.active_upload_control
        progress_lock=Lock()
        # Resolve progress events in O(1) rather than scanning the remaining
        # file list for every callback (which becomes quadratic for large folders).
        remaining_lookup={}
        for item in remaining:
            relative_path=(item.relative_to(self.local_root).as_posix()
                           if self.local_root and item.is_relative_to(self.local_root) else item.name)
            remaining_lookup[relative_path]=item
            remaining_lookup[str(item)]=item
        overall_indexes={str(item.resolve()): index+1 for index,item in enumerate(paths)}
        persisted_checkpoint_count=0

        def progress_callback(index,total,path,state,message):
            nonlocal persisted_checkpoint_count
            matched=remaining_lookup.get(path)
            if matched is not None:
                overall_index=overall_indexes.get(str(matched.resolve()),index)
                if state in {"uploaded","skipped","failed","queued"}:
                    with progress_lock:
                        completed[str(matched.resolve())]={"state":state,"message":message}
                        persisted_checkpoint_count+=1
                        processed=sum(1 for value in completed.values()
                                      if value.get("state") in {"uploaded","skipped","failed"})
                        should_checkpoint=persisted_checkpoint_count % 5 == 0
                        checkpoint_payload=({**payload,"completed":dict(completed)}
                                            if should_checkpoint else None)
                    summary=f"已处理 {processed} 项"
                    # Snapshot under the progress lock so concurrent workers cannot
                    # mutate the completed map while JSON serialization is running.
                    if checkpoint_payload is not None:
                        update_upload_task(task_id,payload=checkpoint_payload,summary=summary)
                    else:
                        update_upload_task(task_id,summary=summary)
                loop.call_soon_threadsafe(self.update_upload_progress,overall_index,len(paths),str(matched),state,message)
            else:
                loop.call_soon_threadsafe(self.update_upload_progress,index,len(paths),path,state,message)
        try:
            results=await self.run_background(
                upload_paths,repo,self.token_for(repo),remaining,
                payload.get("conflict","skip"),payload.get("commit_message","GitNest image upload"),
                payload.get("remote_subpath",""),payload.get("relative_to"),
                progress_callback=progress_callback,control=control,
                max_workers=int(payload.get("max_workers",3)),
                expected_files=payload.get("file_signatures")
            )
            if results is None:
                update_upload_task(task_id,payload=payload,status="failed",summary="上传执行异常，请检查日志")
                return
            for index,(path,state,msg) in enumerate(results):
                if index < len(remaining):
                    completed[str(remaining[index].resolve())]={"state":state,"message":msg}
                add_log(repo["id"],"upload",path,state,msg)
            cancelled=control.cancelled
            paused=control.paused and not cancelled
            failed=sum(1 for value in completed.values() if value.get("state")=="failed")
            pending=[p for p in paths if completed.get(str(p.resolve()),{}).get("state") not in {"uploaded","skipped"}]
            if not pending:
                status="completed";summary="全部图片已处理"
            elif cancelled:
                status="cancelled";summary=f"用户取消任务，仍有 {len(pending)} 张未处理"
            elif paused:
                status="paused";summary=f"已暂停，剩余 {len(pending)} 张"
            else:
                status="failed";summary=f"有 {len(pending)} 张未成功处理，其中失败 {failed} 张；可继续重试"
            update_upload_task(task_id,payload=payload,status=status,summary=summary)
            self.status.value=f"任务 #{task_id}：{summary}"
            self.upload_details.value=summary
            self.upload_details.visible=True
            self.retry_failed_button.visible=status=="failed"
            self.confirm_overwrite.value=False
            self.upload_progress.value=1 if status=="completed" else 0
            if any(value.get("state")=="uploaded" for value in completed.values()):
                self.remote_items=[];self.remote_cache={};self.gallery.controls.clear();self.remote_card_images={};self.remote_card_states={};self.remote_shown=0;self.remote_load_more.visible=False;self.remote_gallery_loaded=False;self.remote_gallery_host.content=self.remote_empty
        except Exception as ex:
            update_upload_task(task_id,payload=payload,status="failed",summary=f"任务异常：{ex}")
            self.status.value=f"任务 #{task_id} 执行失败：{ex}"
        finally:
            self.active_upload_control=None
            self.active_task_payload=None
            self.active_task_id=None
            self.pause_upload_button.disabled=True
            self.resume_upload_button.disabled=True
            self.cancel_upload_button.disabled=True
            self.upload_progress.visible=False
            self.upload_button.disabled=not self.local_files
            self.folder_upload_button.disabled=not (self.local_mode=="folder" and bool(self.local_files))
            self.refresh_upload_queue()
            self.refresh_saved_tasks()
            self.page.update()

    def pause_upload(self,e=None):
        if self.active_upload_control is None:return
        self.active_upload_control.pause()
        if self.active_task_id is not None and self.active_task_payload is not None:
            update_upload_task(self.active_task_id,payload=self.active_task_payload,status="paused",summary="暂停请求已发送，当前文件结束后暂停")
        self.pause_upload_button.disabled=True
        self.resume_upload_button.disabled=False
        self.status.value="正在完成当前图片，随后暂停……"
        self.page.update()

    def resume_upload(self,e=None):
        if self.active_upload_control is None:return
        self.active_upload_control.resume()
        if self.active_task_id is not None and self.active_task_payload is not None:
            update_upload_task(self.active_task_id,payload=self.active_task_payload,status="running",summary="继续上传中")
        self.pause_upload_button.disabled=False
        self.resume_upload_button.disabled=True
        self.status.value="继续上传中……"
        self.page.update()

    def cancel_upload(self,e=None):
        if self.active_upload_control is None:return
        self.active_upload_control.cancel()
        self.pause_upload_button.disabled=True
        self.resume_upload_button.disabled=True
        self.cancel_upload_button.disabled=True
        self.status.value="正在停止任务（当前正在进行的单张图片请求结束后生效）……"
        self.page.update()

    def refresh_saved_tasks(self):
        if not hasattr(self,"saved_tasks"):return
        self.saved_tasks.controls=[]
        rows=upload_task_rows(30)
        for task in rows:
            state=task["status"]
            state_label=TASK_STATE_LABELS.get(state,state)
            can_resume=state in {"paused","failed","queued"}
            selected=task["id"]==self.selected_saved_task_id
            accent=T.ORANGE if selected else T.BORDER
            hint="已在上传队列中显示" if selected else "点击任务查看上传队列"
            self.saved_tasks.controls.append(ft.Container(
                padding=12,border=ft.Border.all(1,accent),border_radius=T.RADIUS_CONTROL,
                bgcolor=T.ORANGE_SOFT if selected else T.SURFACE,ink=True,
                on_click=lambda e,tid=task["id"]:self.show_saved_task_in_queue(tid),
                content=ft.Row([
                    ft.Column([ft.Text(f"任务 #{task['id']} · {state_label}",weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
                               ft.Text(task["summary"],size=11,color=T.TEXT_SECONDARY),
                               ft.Text(task["created_at"],size=10,color=T.TEXT_MUTED),
                               ft.Text(hint,size=10,color=accent)],expand=True),
                    T.secondary_button("继续 / 重试",None,
                        lambda e,tid=task["id"]:self.page.run_task(self.resume_saved_task,tid),
                        disabled=not can_resume or self.active_upload_control is not None)
                ])))
        if not rows:
            self.saved_tasks.controls=[ft.Text("暂无历史上传任务",size=12,color=T.TEXT_MUTED)]
        if self.page:self.page.update()

    def show_saved_task_in_queue(self,task_id):
        """Load a historical task's per-file states into the upload queue view."""
        if self.active_upload_control is not None:
            self.status.value="当前有上传任务正在进行，请先完成或暂停后再查看历史任务队列"
            self.page.update()
            return
        task=get_upload_task(task_id)
        if not task:
            self.status.value="找不到该上传任务"
            self.page.update()
            return
        payload=task.get("payload") or {}
        completed=payload.get("completed") or {}
        rows=[]
        for value in payload.get("paths",[]):
            key=str(Path(value).resolve())
            info=completed.get(key) or completed.get(value) or {}
            rows.append({"path":value,"state":info.get("state","queued"),
                         "message":info.get("message","等待上传")})
        self.upload_queue_rows=rows
        self.selected_saved_task_id=task_id
        self.queue_expanded=True
        self.upload_progress.visible=False
        self.upload_progress.value=0
        self.retry_failed_button.visible=False
        self.pause_upload_button.disabled=True
        self.resume_upload_button.disabled=True
        self.cancel_upload_button.disabled=True
        self.refresh_upload_queue()
        self.refresh_saved_tasks()
        state_label=TASK_STATE_LABELS.get(task["status"],task["status"])
        self.status.value=f"任务 #{task_id}（{state_label}）已载入上传队列：共 {len(rows)} 项"
        self.page.update()

    async def resume_saved_task(self,task_id):
        if self.active_upload_control is not None:
            self.status.value="请先暂停或结束当前任务"
            self.page.update()
            return
        task=get_upload_task(task_id)
        if not task:
            self.status.value="找不到该上传任务"
            self.page.update()
            return
        repo=next((r for r in repositories() if r["id"]==task["repository_id"]),None)
        if not repo:
            self.status.value="原仓库配置已删除，无法恢复该任务"
            self.page.update()
            return
        payload=task["payload"]
        self.local_files=[Path(p) for p in payload.get("paths",[])]
        self.local_root=Path(payload["relative_to"]) if payload.get("relative_to") else None
        self.local_mode="folder" if self.local_root else "files"
        self.conflict.value=payload.get("conflict","skip")
        self.remote_subpath.value=payload.get("remote_subpath","")
        self.commit_message.value=payload.get("commit_message","GitNest image upload")
        self.upload_workers.value=str(payload.get("max_workers",3))
        self.local_summary.value=f"恢复任务 #{task_id}：{len(self.local_files)} 张图片"
        missing=[p for p in payload.get("paths",[]) if not Path(p).is_file()]
        if missing:
            self.status.value=f"有 {len(missing)} 个原文件已不存在，请恢复原文件后再继续"
            self.page.update()
            return
        await self.execute_upload_task(task_id,payload,repo)

    async def pick_folder(self,e):
        try:
            selected=await self.file_picker.get_directory_path(dialog_title="选择包含图片的目录")
            if not selected:return
            self.local_folder.value=selected
            self.local_root=Path(selected).expanduser().resolve()
            self.local_mode="folder"
            files=await self.run_background(scan_images,selected)
            if files is None:return
            if not files:
                self.clear_local_selection()
                raise ValueError("该目录及其子目录中没有找到支持的图片")
            await self.set_local_files(files)
            self.folder_upload_button.disabled=False
            self.status.value=f"已扫描目录：找到 {len(files)} 张图片（保留目录结构）"
            self.page.update()
        except Exception as ex:
            self.status.value=f"选择目录失败：{ex}"
            self.page.update()

    def update_upload_progress(self,index,total,path,state,message=""):
        target=str(path)
        row=next((item for item in self.upload_queue_rows
                  if str(Path(item["path"]).resolve())==str(Path(target).resolve())),None)
        if row is not None:
            row["state"]=state
            row["message"]=message
            self.refresh_upload_queue()
        self._apply_local_card_state(str(Path(target).resolve()),state,message)
        done=sum(1 for item in self.upload_queue_rows
                 if item["state"] in {"uploaded","skipped","failed"})
        self.upload_progress.value=(done/total) if total else 1
        self.status.value=f"上传进度 {done}/{total} · {UPLOAD_STATE_LABELS.get(state,state)}：{Path(target).name}"
        self.page.update()

    async def run_background(self,fn,*args,**kwargs):
        self.status.value="正在处理，请稍候……";self.page.update()
        try:return await asyncio.to_thread(fn,*args,**kwargs)
        except Exception as ex:self.status.value=f"操作失败：{ex}";self.page.update();return None

    def _set_remote_loading(self,visible,text=None):
        self.remote_loading.visible=visible
        self.remote_load_button.disabled=visible
        if text:
            self.remote_loading_text.value=text
        self.page.update()

    async def load_remote(self,e):
        self._set_remote_loading(True,"正在读取远程图片列表……")
        try:
            repo=self.current_repo()
            token=self.token_for(repo)
            items=await self.run_background(remote_images,repo,token)
            if items is None:return
            self.remote_items=items
            self.remote_gallery_loaded=True
            self.remote_gallery_host.visible=True
            self.remote_cache={}
            self.remote_shown=min(self.remote_page_size,len(items))
            self.gallery.controls=[]
            if items:
                self.remote_gallery_host.content=self.gallery
                # Show the cards immediately; thumbnails fill in as they are ready.
                self.render_remote_gallery()
                self._set_remote_loading(True,f"正在生成缩略图（共 {len(items)} 张）……")
            else:
                self.remote_empty.value="该仓库目录中没有图片。"
                self.remote_gallery_host.content=self.remote_empty
                self.remote_load_more.visible=False
            self.status.value=f"已读取 {len(items)} 张图片，正在后台生成缩略图……"
            self.page.update()

            loop=asyncio.get_running_loop()
            progress={"done":0,"failed":0}
            def on_thumbnail(path,entry):
                def apply():
                    self.remote_cache[path]=entry
                    progress["done"]+=1
                    if entry.get("error"):
                        progress["failed"]+=1
                    self._update_remote_card(path,entry)
                    if progress["done"]%10==0 or progress["done"]==len(items):
                        detail=f"（失败 {progress['failed']}）" if progress["failed"] else ""
                        self.remote_loading_text.value=(f"正在生成缩略图 "
                            f"{progress['done']}/{len(items)}{detail}……")
                        self.status.value=f"缩略图 {progress['done']}/{len(items)}{detail}……"
                        self.page.update()
                loop.call_soon_threadsafe(apply)
            cached=await self.run_background(
                cache_remote_thumbnails,repo,token,items,str(CACHE_DIR),
                progress_callback=on_thumbnail,
            )
            if cached is None:return
            self.remote_cache=cached
            self.render_remote_gallery()
            failed=sum(1 for value in cached.values() if value.get("error"))
            self.status.value=f"远程读取完成：{len(items)} 张图片；缩略图失败 {failed} 张"
            self.page.update()
        except Exception as ex:
            self.status.value=f"读取失败：{ex}"
            self.page.update()
        finally:
            self._set_remote_loading(False)

    def filter_remote_gallery(self,e=None):
        self.remote_shown=self.remote_page_size
        self.render_remote_gallery()

    def load_more_remote_gallery(self,e=None):
        self.remote_shown+=self.remote_page_size
        self.render_remote_gallery()

    def _update_remote_card(self,path,entry):
        controls=self.remote_card_images.get(path)
        if not controls:
            return
        thumbnail=entry.get("thumbnail")
        if thumbnail:
            controls["image"].src=thumbnail
            controls["image"].visible=True
            controls["placeholder"].visible=False

    def _set_remote_download_state(self,path,state):
        """Update a remote card's download badge and remember the state."""
        info=self.remote_card_states.get(path)
        if info is None:
            return
        info["state"]=state
        badge=info.get("badge")
        if badge is None:
            return
        label={"downloading":"下载中……","downloaded":"已下载",
               "skipped":"已跳过","failed":"下载失败"}.get(state,"")
        badge.value=label
        badge.color=T.STATE_COLORS.get(state,T.ORANGE)
        badge.visible=bool(label)

    def render_remote_gallery(self):
        query=(self.remote_search.value or "").strip().casefold()
        image_items=[]
        for item in self.remote_items:
            suffix=Path(item.name).suffix.lower().lstrip(".")
            kind=suffix if suffix in {"jpg","jpeg","png","webp","gif"} else "other"
            selected=self.remote_type.value or "all"
            if selected!="all" and not (
                selected=="jpg" and kind in {"jpg","jpeg"} or selected=="other" and kind=="other" or kind==selected
            ):
                continue
            if query and query not in item.name.casefold() and query not in item.path.casefold():
                continue
            image_items.append(item)
        sort_mode=self.remote_sort.value or "name_asc"
        if sort_mode=="name_desc":
            image_items.sort(key=lambda x:x.name.casefold(),reverse=True)
        elif sort_mode=="size_desc":
            image_items.sort(key=lambda x:x.size,reverse=True)
        elif sort_mode=="size_asc":
            image_items.sort(key=lambda x:x.size)
        else:
            image_items.sort(key=lambda x:x.name.casefold())
        self.gallery.controls=[]
        self.remote_card_images={}
        if self.remote_items:
            self.remote_empty.value="没有匹配的图片，请调整搜索关键词或格式筛选。"
        # The remote page is the only scroll owner. The gallery is a wrapping Row,
        # never an expanding native scroll viewport.
        self.remote_gallery_host.content=self.gallery if image_items else self.remote_empty
        shown=image_items[:self.remote_shown]
        self.remote_count.value=f"显示 {len(shown)} / 共 {len(self.remote_items)} 张"
        self.remote_load_more.visible=len(shown)<len(image_items)
        self.remote_load_more.text=f"加载更多远程图片（已显示 {len(shown)}/{len(image_items)}）"
        for item in shown:
            entry=self.remote_cache.get(item.path,{})
            thumbnail=entry.get("thumbnail")
            image=ft.Image(src=thumbnail or "",width=180,height=120,fit=ft.BoxFit.CONTAIN,
                           visible=bool(thumbnail))
            waiting=not entry.get("error")
            placeholder=ft.Container(width=180,height=120,alignment=ft.Alignment.CENTER,
                visible=not thumbnail,bgcolor=T.SURFACE_SOFT,border_radius=T.RADIUS_CONTROL,
                content=ft.Column([ft.Icon(T.Icon.IMAGE if waiting else T.Icon.BROKEN_IMAGE,size=32,color=T.TEXT_MUTED),
                    ft.Text("缩略图生成中……" if waiting else "缩略图不可用",size=11,color=T.TEXT_MUTED)],
                    alignment=ft.MainAxisAlignment.CENTER))
            image_control=ft.Stack(alignment=ft.Alignment.CENTER,width=180,height=120,
                                   controls=[placeholder,image])
            self.remote_card_images[item.path]={"image":image,"placeholder":placeholder}
            dl_info=self.remote_card_states.setdefault(item.path,{})
            dl_state=dl_info.get("state")
            dl_badge=ft.Text(
                {"downloading":"下载中……","downloaded":"已下载","skipped":"已跳过","failed":"下载失败"}.get(dl_state, ""),
                size=10,color=T.STATE_COLORS.get(dl_state,T.ORANGE),
                visible=bool(dl_state),max_lines=1,overflow=ft.TextOverflow.ELLIPSIS)
            dl_info["badge"]=dl_badge
            card=T.card(ft.Column([
                ft.Container(height=126,alignment=ft.Alignment.CENTER,content=image_control),
                ft.Text(item.name,max_lines=1,overflow=ft.TextOverflow.ELLIPSIS,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
                ft.Text(T.format_bytes(item.size),size=11,color=T.TEXT_SECONDARY),
                dl_badge,
                ft.Text(item.path,size=10,color=T.TEXT_MUTED,max_lines=2,overflow=ft.TextOverflow.ELLIPSIS),
                ft.Row([T.icon_button(T.Icon.PREVIEW,"查看大图",
                            lambda e,it=item:self.page.run_task(self.preview_image,it)),
                        T.icon_button(T.Icon.DOWNLOAD,"下载",
                            lambda e,it=item:self.page.run_task(self.download_single,it))],
                       alignment=ft.MainAxisAlignment.END)
            ]),width=220,padding=10,radius=T.RADIUS_CONTROL)
            self.gallery.controls.append(card)
        self.page.update()

    def toggle_upload_queue(self,e=None):
        self.queue_expanded=not self.queue_expanded
        self.queue_body.visible=self.queue_expanded
        self.queue_toggle.icon=T.Icon.EXPAND_LESS if self.queue_expanded else T.Icon.EXPAND_MORE
        self.queue_toggle.tooltip="收起上传任务队列" if self.queue_expanded else "展开上传任务队列"
        self.page.update()

    def refresh_upload_queue(self):
        labels=UPLOAD_STATE_LABELS
        colors=UPLOAD_STATE_COLORS
        counts={key:sum(1 for row in self.upload_queue_rows if row["state"]==key) for key in labels}
        total=len(self.upload_queue_rows)
        self.queue_summary.value=(
            f"上传任务队列  ·  共 {total} 项  ·  "
            f"排队 {counts['queued']}  ·  上传中 {counts['uploading']}  ·  "
            f"成功 {counts['uploaded']}  ·  跳过 {counts['skipped']}  ·  失败 {counts['failed']}"
        )
        self.queue_list.controls=[]
        for row in self.upload_queue_rows:
            state=row.get("state","queued")
            name=Path(row["path"]).name
            message=row.get("message","")
            self.queue_list.controls.append(
                ft.Container(
                    padding=ft.Padding(10,8,10,8),
                    border_radius=T.RADIUS_CONTROL,
                    bgcolor=T.SURFACE,
                    border=ft.Border.all(1,T.BORDER),
                    content=ft.Row([
                        ft.Container(width=7,height=7,border_radius=4,
                                     bgcolor=colors.get(state,T.STATE_COLORS["queued"])),
                        ft.Column([
                            ft.Text(name,size=12,weight=ft.FontWeight.W_600,color=T.TEXT_PRIMARY,
                                    max_lines=1,overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(f"{labels.get(state,state)} · {message}" if message else labels.get(state,state),
                                    size=10,color=colors.get(state,T.STATE_COLORS["queued"]),
                                    max_lines=2,overflow=ft.TextOverflow.ELLIPSIS)
                        ],spacing=2,expand=True)
                    ],spacing=10)
                )
            )
        self.queue_panel.visible=bool(self.upload_queue_rows)
        self.queue_body.visible=self.queue_expanded and bool(self.upload_queue_rows)
        self.queue_toggle.icon=T.Icon.EXPAND_LESS if self.queue_expanded else T.Icon.EXPAND_MORE
        if self.page:
            self.page.update()

    async def retry_single_file(self,path,e=None):
        """Re-upload one failed image without re-uploading the whole batch."""
        path=Path(path)
        key=str(path.resolve())
        # Give immediate, visible feedback the moment the retry is clicked.
        self._apply_local_card_state(key,"uploading","排队重试中……")
        self.status.value=f"正在重试：{path.name}"
        self.page.update()
        if self.active_upload_control is not None:
            self._apply_local_card_state(key,"queued","等待当前任务结束后重试")
            self.status.value="当前有上传任务正在进行，请先完成后再重试单张"
            self.page.update()
            return
        if not path.is_file():
            self._apply_local_card_state(key,"failed","原文件已不存在，无法重试")
            self.status.value=f"重试失败：原文件已不存在（{path.name}）"
            self.page.update()
            return
        try:
            repo=self.current_repo()
            self._apply_local_card_state(key,"uploading","正在重试上传")
            expected={key:{"size":path.stat().st_size,"mtime_ns":path.stat().st_mtime_ns}}
            results=await self.run_background(
                upload_paths,repo,self.token_for(repo),[path],
                self.conflict.value,
                self.commit_message.value or "GitNest image upload",
                self.remote_subpath.value or "",
                self.local_root if self.local_mode=="folder" and self.local_root else None,
                max_workers=1,expected_files=expected,
            )
            if results is None:
                self._apply_local_card_state(key,"failed","重试执行异常")
                self.status.value=f"重试失败：{path.name}（执行异常）"
            else:
                _,state,message=results[0]
                self._apply_local_card_state(key,state,message)
                add_log(repo["id"],"upload",str(path),
                        "success" if state=="uploaded" else state,message)
                self.status.value=f"重试{UPLOAD_STATE_LABELS.get(state,state)}：{path.name}"
                # Keep the task queue row in sync with the card result.
                row=next((item for item in self.upload_queue_rows
                          if str(Path(item["path"]).resolve())==key),None)
                if row is not None:
                    row["state"]=state
                    row["message"]=message
                    self.refresh_upload_queue()
                if state=="uploaded":
                    self.retry_failed_button.visible=any(
                        r["state"]=="failed" for r in self.upload_queue_rows)
                    self.remote_items=[];self.remote_cache={};self.gallery.controls.clear()
                    self.remote_card_images={};self.remote_card_states={};self.remote_shown=0
                    self.remote_load_more.visible=False
                    self.remote_gallery_loaded=False
                    self.remote_gallery_host.content=self.remote_empty
        except Exception as ex:
            self._apply_local_card_state(key,"failed",str(ex))
            self.status.value=f"重试失败：{ex}"
        self.page.update()

    async def retry_failed_uploads(self,e=None):
        failed=[Path(row["path"]) for row in self.upload_queue_rows if row["state"]=="failed"]
        failed=[path for path in failed if path.is_file()]
        if not failed:
            self.status.value="没有可重试的失败任务（请检查原文件是否仍存在）"
            self.page.update()
            return
        self.local_files=failed
        self.local_summary.value=f"准备重试 {len(failed)} 张失败图片"
        await self.upload_selected(e)

    async def preview_image(self,item):
        try:
            repo=self.current_repo()
            cached=await self.run_background(cache_remote_thumbnails,repo,self.token_for(repo),[item],str(CACHE_DIR))
            entry=(cached or {}).get(item.path,{})
            if entry.get("original"):
                self.page.show_dialog(ft.AlertDialog(
                    title=ft.Text(item.name,weight=ft.FontWeight.W_700,color=T.TEXT_PRIMARY),
                    content=ft.Container(bgcolor=T.SURFACE_SOFT,border_radius=T.RADIUS_CARD,padding=8,
                        content=ft.Image(src=entry["original"],width=620,height=480,fit=ft.BoxFit.CONTAIN)),
                    actions=[T.primary_button("关闭",T.Icon.CHECK,lambda e:self.page.pop_dialog())],
                    actions_alignment=ft.MainAxisAlignment.END))
            else:
                raise ValueError(entry.get("error") or "图片缓存失败")
        except Exception as ex:self.status.value=f"预览失败：{ex}";self.page.update()

    def _show_download_progress(self,text,value=None):
        self.download_text.value=text
        self.download_bar.value=value
        self.download_progress.visible=True
        self.page.update()

    async def download_single(self,item):
        try:
            if not self.download_folder.value:raise ValueError("请先选择独立的下载目录")
            if self.download_conflict.value=="overwrite" and not self.confirm_download_overwrite.value:
                raise ValueError("覆盖模式会替换本地同名文件，请先勾选覆盖确认")
            repo=self.current_repo()
            self._set_remote_download_state(item.path,"downloading")
            self._show_download_progress(f"正在下载：{item.name}")
            result=await self.run_background(download_one,repo,self.token_for(repo),item.path,
                self.download_folder.value,self.download_conflict.value)
            if result is None:
                add_log(repo["id"],"download",item.path,"skipped","本地同名文件已存在，按策略跳过")
                self.status.value=f"已跳过：{item.name}（本地文件已存在）"
                self._set_remote_download_state(item.path,"skipped")
                self._show_download_progress(f"已跳过：{item.name}（本地文件已存在）",1)
            else:
                add_log(repo["id"],"download",item.path,"success",str(result))
                self.status.value=f"下载成功：{result}"
                self._set_remote_download_state(item.path,"downloaded")
                self._show_download_progress(f"下载完成：{item.name}",1)
        except Exception as ex:
            self.status.value=f"下载失败：{ex}"
            self._set_remote_download_state(item.path,"failed")
            self._show_download_progress(f"下载失败：{item.name}",0)
        self.page.update()

    async def download_remote_all(self,e):
        try:
            if not self.download_folder.value:raise ValueError("请先选择独立的下载目录")
            self.save_preferences()
            if not self.remote_items:raise ValueError("请先读取远程图片")
            if self.download_conflict.value=="overwrite" and not self.confirm_download_overwrite.value:
                raise ValueError("覆盖模式会替换本地同名文件，请先勾选覆盖确认")
            repo=self.current_repo()
            total=len(self.remote_items)
            self._show_download_progress(f"正在下载 0/{total}",0)
            loop=asyncio.get_running_loop()
            def on_progress(path,state,message,done,count):
                def apply():
                    self._set_remote_download_state(path,state)
                    self.download_text.value=f"正在下载 {done}/{count}：{Path(path).name}"
                    self.download_bar.value=(done/count) if count else 1
                    self.page.update()
                loop.call_soon_threadsafe(apply)
            results=await self.run_background(download_all,repo,self.token_for(repo),
                self.download_folder.value,self.remote_items,self.download_conflict.value,
                max_workers=int(self.download_workers.value or "4"),
                progress_callback=on_progress)
            if results is None:return
            counts={"downloaded":0,"skipped":0,"failed":0}
            for path,state,msg in results:
                counts[state]=counts.get(state,0)+1
                add_log(repo["id"],"download",path,"success" if state=="downloaded" else state,msg)
            summary=(f"批量下载完成：成功 {counts['downloaded']}，跳过 {counts['skipped']}，"
                     f"失败 {counts['failed']}")
            self.status.value=summary
            self._show_download_progress(summary,1)
        except Exception as ex:
            self.status.value=f"下载失败：{ex}"
            self.download_text.value=f"下载失败：{ex}"
            self.download_progress.visible=True
        self.page.update()

    async def upload_local(self,e):
        if self.local_mode!="folder" or not self.local_root:
            self.status.value="请先选择本地图片目录"
            self.page.update()
            return
        await self.upload_selected(e)

    def update_sync_selection(self, path, checked):
        if checked:
            self.sync_selected.add(path)
        else:
            self.sync_selected.discard(path)
        selected=[row for row in self.sync_rows if row["path"] in self.sync_selected]
        uploads=sum(1 for row in selected if row["action"]=="upload")
        downloads=sum(1 for row in selected if row["action"]=="download")
        self.sync_selection_summary.value=f"已勾选 {len(selected)} 项：上传 {uploads}，下载 {downloads}（内容不同/比对失败的项目不会自动同步）"
        self.sync_upload_button.disabled=uploads==0
        self.sync_download_button.disabled=downloads==0
        self.page.update()

    async def sync_preview(self,e):
        try:
            if not self.local_folder.value:
                raise ValueError("请先选择本地目录")
            if not self.remote_items:
                raise ValueError("请先读取远程图片")
            repo=self.current_repo()
            rows=await self.run_background(compare_folders,repo,self.token_for(repo),self.local_folder.value,self.remote_items)
            if rows is None:
                return
            self.sync_rows=rows
            self.sync_selected=set()
            self.sync_result_list.controls=[]
            labels={"local_only":"仅本地 · 可上传","remote_only":"仅远程 · 可下载",
                    "same":"内容一致","different":"内容不同 · 需要人工确认","error":"比对失败 · 暂不可同步"}
            for row in rows:
                actionable=row["status"] in {"local_only","remote_only"}
                checkbox=ft.Checkbox(
                    value=False,disabled=not actionable,
                    on_change=lambda event,p=row["path"]:self.update_sync_selection(p,event.control.value)
                )
                details=f"本地：{row.get('local_size') if row.get('local_size') is not None else '-'} bytes  |  远程：{row.get('remote_size') if row.get('remote_size') is not None else '-'} bytes"
                if row.get("error"):
                    details+=f"  |  {row['error']}"
                self.sync_result_list.controls.append(
                    ft.Container(
                        padding=ft.Padding(10,8,10,8),
                        border=ft.Border.all(1,T.BORDER),
                        border_radius=T.RADIUS_CONTROL,
                        bgcolor=T.SURFACE_SOFT,
                        content=ft.Row([
                            checkbox,
                            ft.Column([
                                ft.Text(f"{labels[row['status']]}  |  {row['path']}",
                                        weight=ft.FontWeight.W_600,color=T.TEXT_PRIMARY),
                                ft.Text(details,size=11,color=T.TEXT_SECONDARY)
                            ],spacing=2,expand=True)
                        ],vertical_alignment=ft.CrossAxisAlignment.CENTER)
                    )
                )
            counts={key:sum(1 for row in rows if row["status"]==key) for key in labels}
            summary="比较完成："+"；".join(f"{labels[k]} {v}" for k,v in counts.items() if v)
            self.preview_text.value=summary if rows else "两端没有图片文件"
            self.sync_selection_summary.value="请勾选需要上传或下载的项目；内容不同的文件需先人工确认。"
            self.sync_upload_button.disabled=True
            self.sync_download_button.disabled=True
            self.status.value="差异分析完成：仅本地和仅远程项目可勾选执行"
        except Exception as ex:
            self.preview_text.value=f"比较失败：{ex}"
            self.status.value=f"同步比较失败：{ex}"
        self.page.update()

    async def sync_upload_selected(self,e=None):
        try:
            selected=[row for row in self.sync_rows
                      if row["path"] in self.sync_selected and row["action"]=="upload"]
            if not selected:
                raise ValueError("请先勾选仅本地的图片")
            if self.conflict.value=="overwrite" and not self.confirm_overwrite.value:
                raise ValueError("覆盖远程文件需要先勾选覆盖确认")
            root=Path(self.local_folder.value).expanduser().resolve()
            paths=[(root / row["path"]).resolve() for row in selected]
            if any(not path.is_relative_to(root) or not path.is_file() for path in paths):
                raise ValueError("部分本地文件已不存在或路径异常，请重新比较")
            self.local_root=root
            self.local_mode="folder"
            self.local_files=paths
            self.local_summary.value=f"同步待上传 {len(paths)} 张图片"
            self.page.update()
            await self.upload_selected(e)
            # Upload task completion is tracked by the existing persistent task center.
        except Exception as ex:
            self.status.value=f"同步上传失败：{ex}"
            self.page.update()

    async def sync_download_selected(self,e=None):
        try:
            selected=[row for row in self.sync_rows
                      if row["path"] in self.sync_selected and row["action"]=="download"]
            if not selected:
                raise ValueError("请先勾选仅远程的图片")
            if not self.download_folder.value:
                raise ValueError("请先设置独立的下载目录")
            if self.download_conflict.value=="overwrite" and not self.confirm_download_overwrite.value:
                raise ValueError("覆盖本地文件需要先勾选覆盖确认")
            selected_paths={row["path"] for row in selected}
            items=[item for item in self.remote_items
                   if any(item.path.endswith("/"+path) or item.path==path for path in selected_paths)]
            if len(items)!=len(selected):
                raise ValueError("远程文件列表已变化，请重新读取远程图片并比较")
            repo=self.current_repo()
            results=await self.run_background(download_all,repo,self.token_for(repo),
                self.download_folder.value,items,self.download_conflict.value,
                max_workers=int(self.download_workers.value or "4"))
            if results is None:
                return
            counts={"downloaded":0,"skipped":0,"failed":0}
            for path,state,message in results:
                counts[state]=counts.get(state,0)+1
                add_log(repo["id"],"sync_download",path,state,message)
            self.status.value=f"选中项下载完成：成功 {counts['downloaded']}，跳过 {counts['skipped']}，失败 {counts['failed']}"
            self.sync_selected.clear()
            self.update_sync_selection("",False)
        except Exception as ex:
            self.status.value=f"同步下载失败：{ex}"
        self.page.update()

    def refresh_history(self,e=None):
        self.history_rows.controls=[]
        for row in logs():
            self.history_rows.controls.append(ft.ListTile(title=ft.Text(f"{row['action']} · {row['file_path']} · {row['status']}"),
                subtitle=ft.Text(f"{row['repository_name'] or '仓库'} · {row['message']} · {row['created_at']}")))
        self.page.update()

def main(page: ft.Page):
    initialize()
    GitNestApp(page)
