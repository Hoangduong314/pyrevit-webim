# -*- coding: utf-8 -*-
import clr
import os
import io
import re
import json
import ntpath
import posixpath
import base64
import System
import traceback

from pyrevit import forms, script, revit, DB
from System.Windows import Window, WindowStartupLocation
from System.IO import File
from System.Windows.Media import SolidColorBrush, Color

# Load WebView2
clr.AddReference("Microsoft.Web.WebView2.Wpf")
clr.AddReference("Microsoft.Web.WebView2.Core")
from Microsoft.Web.WebView2.Wpf import WebView2

try:
    from urllib import unquote
    from urllib import unquote_plus
except ImportError:
    from urllib.parse import unquote
    from urllib.parse import unquote_plus

try:
    text_type = unicode
    binary_types = (bytearray,)
except NameError:
    text_type = str
    binary_types = (bytes, bytearray)


class RuntimeConfig(object):
    pass


class ResolvedElementTarget(object):
    def __init__(self, element, source_file=u"", link_instance=None, link_document=None):
        self.Element = element
        self.SourceFile = to_text(source_file)
        self.LinkInstance = link_instance
        self.LinkDocument = link_document

    @property
    def IsLinked(self):
        return self.LinkInstance is not None

    @property
    def HostElementId(self):
        if self.IsLinked:
            return self.LinkInstance.Id
        return self.Element.Id


class ClashItem(object):
    def __init__(
        self,
        row_key,
        row_html_index,
        name,
        status,
        date,
        item1_id,
        item1_file,
        item2_id,
        item2_file,
        img_rel_path,
    ):
        self.RowKey = row_key
        self.RowHtmlIndex = row_html_index
        self.Name = name
        self.Status = status
        self.Date = date
        self.ImageRelPath = img_rel_path
        self.Item1_ID = item1_id
        self.Item1_File = item1_file
        self.Item2_ID = item2_id
        self.Item2_File = item2_file
        self.DisplayId = item1_id
        self.ActiveSide = 1

    def set_display_context(self, selected_nwc=None):
        self.DisplayId = self.Item1_ID
        self.ActiveSide = 1

        if selected_nwc and self.Item2_File == selected_nwc and self.Item1_File != selected_nwc:
            self.DisplayId = self.Item2_ID
            self.ActiveSide = 2

    def build_side_view_model(self, side_index):
        if side_index == 1:
            element_id = self.Item1_ID
            file_name = self.Item1_File
        else:
            element_id = self.Item2_ID
            file_name = self.Item2_File

        return {
            "sideIndex": side_index,
            "file": to_text(file_name),
            "id": to_text(element_id),
            "isActive": self.ActiveSide == side_index,
        }

    def to_view_model(self, html_folder):
        full_img_path = resolve_image_reference(html_folder, self.ImageRelPath)
        return {
            "rowKey": to_text(self.RowKey),
            "name": to_text(self.Name),
            "status": to_text(self.Status),
            "displayId": to_text(self.DisplayId),
            "date": to_text(self.Date),
            "imagePath": to_text(full_img_path),
            "side1": self.build_side_view_model(1),
            "side2": self.build_side_view_model(2),
        }


class ModernWebView(Window):
    def __init__(self):
        Window.__init__(self)

        self.Title = "Modern Clash Viewer"
        self.Width = 1000
        self.Height = 700
        self.WindowStartupLocation = WindowStartupLocation.CenterScreen
        self.Background = SolidColorBrush(Color.FromRgb(30, 30, 30))

        self.webView = WebView2()
        self.Content = self.webView

        self.clash_data = []
        self.clash_lookup = {}
        self.original_statuses = {}
        self.html_folder = ""
        self.current_file_path = ""
        self.file_options = set()
        self.selected_nwc_file = None
        self.selected_row_key = None
        self.selected_element_id = None
        self.status_column_index = 1
        self.highlighted_view_id = None
        self.highlighted_category_ids = []
        self.highlighted_element_ids = []
        self.solid_fill_pattern_id = None
        self.highlight_view_name = "Navisworks check"
        self.runtime_config = RuntimeConfig()

        temp_cache_folder = os.path.join(os.environ.get("TEMP", os.getcwd()), "pyRevit_WebView2_Cache")
        System.Environment.SetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER", temp_cache_folder)

        self.webView.CoreWebView2InitializationCompleted += self.on_webview_ready
        self.webView.EnsureCoreWebView2Async(None)

    def on_webview_ready(self, sender, args):
        if args.IsSuccess:
            html_path = script.get_bundle_file("ui.html")
            file_uri = "file:///" + html_path.replace("\\", "/")
            self.webView.CoreWebView2.Navigate(file_uri)
            self.webView.WebMessageReceived += self.on_message_received
        else:
            forms.alert("Error initializing browser: " + str(args.InitializationException))

    def get_tool_config(self):
        try:
            return script.get_config()
        except Exception:
            return self.runtime_config

    def save_tool_config(self):
        try:
            script.save_config()
        except Exception:
            pass

    def on_message_received(self, sender, args):
        try:
            payload = self.get_message_payload(args)
            action = payload.get("action")

            if action == "select_file":
                self.SelectFile_Click()
            elif action == "ui_ready":
                self.RestoreConfig()
            elif action == "row_selected":
                self.handle_row_selected(payload)
            elif action == "load_image":
                self.LoadImageBase64(payload.get("image_path", ""))
            elif action == "update_status":
                self.handle_status_update(payload)
            elif action == "save_report":
                self.UpdateReport_Click()
            elif action == "show_in_view":
                self.ShowInView_Click()
            elif action == "highlight_in_view":
                self.HighlightInView_Click()
        except Exception:
            forms.alert(traceback.format_exc(), title="Data Processing Error")

    def get_message_payload(self, args):
        raw_json = getattr(args, "WebMessageAsJson", None)
        if raw_json:
            payload = json.loads(raw_json)
            if isinstance(payload, dict):
                return payload

        raw_value = args.TryGetWebMessageAsString()
        if not raw_value:
            return {}

        try:
            payload = json.loads(raw_value)
            if isinstance(payload, dict):
                return payload
        except Exception:
            pass

        parts = raw_value.split("|", 1)
        return {
            "action": parts[0],
            "value": parts[1] if len(parts) > 1 else "",
        }

    def handle_row_selected(self, payload):
        self.selected_row_key = to_text(payload.get("row_key", ""))
        self.selected_element_id = to_text(payload.get("selected_id", ""))

        cfg = self.get_tool_config()
        cfg.last_clash_row_key = self.selected_row_key
        cfg.last_clash_id = self.selected_element_id
        self.save_tool_config()

    def handle_status_update(self, payload):
        row_key = to_text(payload.get("row_key", ""))
        new_status = to_text(payload.get("status", ""))
        item = self.clash_lookup.get(row_key)
        if item:
            item.Status = new_status

    def RestoreConfig(self):
        cfg = self.get_tool_config()
        last_file = getattr(cfg, "last_clash_file", "")
        last_nwc = getattr(cfg, "last_nwc_file", "")
        last_row_key = getattr(cfg, "last_clash_row_key", "")

        if last_file and os.path.exists(last_file):
            self.LoadFile(last_file, auto_nwc=last_nwc, auto_select_row_key=last_row_key)

    def call_js(self, function_name, payload=None):
        if payload is None:
            script_text = "{0}();".format(function_name)
        else:
            script_text = "{0}({1});".format(function_name, json.dumps(payload, ensure_ascii=False))
        self.webView.ExecuteScriptAsync(script_text)

    def SelectFile_Click(self):
        file_path = forms.pick_file(file_ext="html")
        if not file_path:
            return
        self.LoadFile(file_path)

    def LoadFile(self, file_path, auto_nwc=None, auto_select_row_key=None):
        self.current_file_path = file_path
        self.html_folder = os.path.dirname(file_path)
        self.selected_row_key = None
        self.selected_element_id = None

        cfg = self.get_tool_config()
        cfg.last_clash_file = file_path
        self.save_tool_config()

        self.call_js("updateFilePath", to_text(file_path))
        self.parse_html_data(file_path)

        if not self.clash_data:
            forms.alert("Could not find clash data in this report.")
            return

        display_list = self.get_display_items(auto_nwc)
        if display_list is None:
            return

        self.call_js("loadClashData", [item.to_view_model(self.html_folder) for item in display_list])

        if auto_select_row_key and auto_select_row_key in self.clash_lookup:
            self.call_js("selectClashByRowKey", to_text(auto_select_row_key))

    def get_display_items(self, auto_nwc=None):
        cfg = self.get_tool_config()
        selected_nwc = None

        if self.file_options:
            sorted_files = sorted(self.file_options)
            if auto_nwc and auto_nwc in self.file_options:
                selected_nwc = auto_nwc
            else:
                selected_nwc = forms.SelectFromList.show(
                    sorted_files,
                    title="Select NWC File to Filter",
                    multiselect=False,
                )
                if not selected_nwc:
                    return None

            self.selected_nwc_file = selected_nwc
            cfg.last_nwc_file = selected_nwc
            self.save_tool_config()
        else:
            self.selected_nwc_file = None
            if hasattr(cfg, "last_nwc_file"):
                cfg.last_nwc_file = ""
                self.save_tool_config()

        display_list = []
        for item in self.clash_data:
            item.set_display_context(self.selected_nwc_file)
            if not self.selected_nwc_file:
                display_list.append(item)
            elif item.Item1_File == self.selected_nwc_file or item.Item2_File == self.selected_nwc_file:
                display_list.append(item)
        return display_list

    def LoadImageBase64(self, img_path):
        try:
            img_path = to_text(img_path).strip()
            if not img_path:
                self.call_js("showBase64Image", "")
                return

            if img_path.startswith("data:"):
                self.call_js("showBase64Image", img_path)
                return

            resolved_img_path = resolve_image_reference(self.html_folder, img_path)
            if not resolved_img_path:
                forms.alert("Image debug:\nraw={0}\nbase={1}\nresolved=<empty>".format(img_path, self.html_folder), title="Image Debug")
                self.call_js("showBase64Image", "")
                return

            dotnet_path = System.String(resolved_img_path)
            if not File.Exists(dotnet_path):
                forms.alert("Image debug:\nraw={0}\nbase={1}\nresolved={2}\nexists=False".format(img_path, self.html_folder, resolved_img_path), title="Image Debug")
                self.call_js("showBase64Image", "")
                return

            encoded = base64.b64encode(bytearray(File.ReadAllBytes(dotnet_path)))
            if not isinstance(encoded, text_type):
                encoded = encoded.decode("utf-8")

            ext = resolved_img_path.lower().rsplit(".", 1)[-1] if "." in resolved_img_path else ""
            mime = "image/jpeg"
            if ext == "png":
                mime = "image/png"
            elif ext == "gif":
                mime = "image/gif"
            elif ext == "bmp":
                mime = "image/bmp"

            self.call_js("showBase64Image", "data:{0};base64,{1}".format(mime, encoded))
        except Exception:
            forms.alert(traceback.format_exc(), title="Image Debug")
            self.call_js("showBase64Image", "")

    def parse_html_data(self, file_path):
        with io.open(file_path, "r", encoding="utf-8") as report_file:
            content = report_file.read()

        full_tr_matches = list(re.finditer(r"<tr.*?>.*?</tr>", content, re.DOTALL | re.IGNORECASE))
        table_matches = list(re.finditer(r"<table\b.*?>.*?</table>", content, re.DOTALL | re.IGNORECASE))
        td_pattern = re.compile(r"<td(?:[^>]*/>|[^>]*>(.*?)</td\s*>)", re.DOTALL | re.IGNORECASE)
        cell_pattern = re.compile(r"<t([dh])\b([^>]*)>(.*?)</t[dh]\s*>", re.DOTALL | re.IGNORECASE)

        def normalize_header_text(value):
            text_value = clean_html_text(value).replace("&nbsp;", " ").strip().lower()
            return re.sub(r"\s+", " ", text_value)

        def header_has_keyword(header_key, keyword):
            if keyword == header_key:
                return True
            if len(keyword) <= 3 and " " not in keyword:
                return keyword in re.findall(r"[a-z0-9]+", header_key)
            return keyword in header_key

        def get_span(attrs, name):
            match = re.search(r'%s\s*=\s*["\']?(\d+)' % name, attrs or "", re.IGNORECASE)
            if not match:
                return 1
            try:
                return max(1, int(match.group(1)))
            except Exception:
                return 1

        def parse_row_cells(row_html):
            parsed_cells = []
            for tag_name, attrs, cell_html in cell_pattern.findall(row_html):
                parsed_cells.append({
                    "tag": tag_name.lower(),
                    "attrs": attrs or "",
                    "html": cell_html,
                    "text": normalize_header_text(cell_html),
                    "colspan": get_span(attrs, "colspan"),
                })
            return parsed_cells

        def build_combined_headers(header_rows):
            expanded_rows = []
            for row_cells in header_rows:
                expanded = []
                for cell in row_cells:
                    for _ in range(cell["colspan"]):
                        expanded.append(cell["text"])
                if expanded:
                    expanded_rows.append(expanded)

            if not expanded_rows:
                return []

            width = max(len(row) for row in expanded_rows)
            combined_headers = []
            for column_index in range(width):
                parts = []
                for row in expanded_rows:
                    if column_index >= len(row):
                        continue
                    cell_value = row[column_index]
                    if not cell_value:
                        continue
                    if not parts or parts[-1] != cell_value:
                        parts.append(cell_value)
                combined_headers.append(" ".join(parts).strip())
            return combined_headers

        def score_table(table_html):
            lowered = table_html.lower()
            score = 0
            if "item 1" in lowered:
                score += 10
            if "item 2" in lowered:
                score += 10
            if "item id" in lowered or "element id" in lowered:
                score += 6
            if "path" in lowered:
                score += 6
            if "clash name" in lowered:
                score += 5
            if "date found" in lowered:
                score += 3
            if "grid location" in lowered:
                score += 2
            return score

        def row_looks_like_data(row_html, row_cells):
            texts = [cell["text"] for cell in row_cells if cell["text"]]
            if not texts:
                return False
            if extract_image_reference(row_html):
                return True
            if any(re.search(r"\b(?:element|item)\s*id\b", text, re.IGNORECASE) and re.search(r"\d{3,}", text) for text in texts):
                return True
            if any(text.startswith("clash") for text in texts) and any(re.search(r"\d{4}/\d{1,2}/\d{1,2}", text) for text in texts):
                return True
            return False

        target_table_match = None
        best_table_score = -1
        for table_match in table_matches:
            table_score = score_table(table_match.group(0))
            if table_score > best_table_score:
                best_table_score = table_score
                target_table_match = table_match

        if target_table_match:
            table_start, table_end = target_table_match.span()
            table_rows = []
            for full_index, tr_match in enumerate(full_tr_matches):
                if tr_match.start() >= table_start and tr_match.end() <= table_end:
                    table_rows.append((full_index, tr_match))
        else:
            table_rows = [(full_index, tr_match) for full_index, tr_match in enumerate(full_tr_matches)]

        header_row_cells = []
        data_rows = []
        for full_index, tr_match in table_rows:
            row_html = tr_match.group(0)
            row_cells = parse_row_cells(row_html)
            if not row_cells:
                continue

            if not data_rows and not row_looks_like_data(row_html, row_cells):
                header_row_cells.append(row_cells)
                continue

            data_rows.append((full_index, tr_match))

        combined_headers = build_combined_headers(header_row_cells)
        header_indices = {}
        for index, header in enumerate(combined_headers):
            if not header:
                continue
            header_indices.setdefault(header, []).append(index)

        def get_sorted_indices(keywords, exclude=None):
            exclude = exclude or []
            for keyword in keywords:
                indices = []
                for header_key, idx_list in header_indices.items():
                    if any(ex in header_key for ex in exclude):
                        continue
                    if header_has_keyword(header_key, keyword):
                        indices.extend(idx_list)
                if indices:
                    return sorted(set(indices))
            return []

        name_indices = get_sorted_indices(["clash name", "name", "description"], exclude=["item", "group", "file", "path", "document", "system", "id"])
        status_indices = get_sorted_indices(["status"])
        date_indices = get_sorted_indices(["date found", "date"])

        item1_id_indices = get_sorted_indices(["item 1 element id", "item 1 item id", "item 1 id", "item 1 guid"])
        item2_id_indices = get_sorted_indices(["item 2 element id", "item 2 item id", "item 2 id", "item 2 guid"])
        generic_id_indices = get_sorted_indices(["element id", "item id", "guid", "id"], exclude=["grid", "image", "name", "description", "type"])

        item1_path_indices = get_sorted_indices(["item 1 path", "item 1 file", "item 1 document", "item 1 source file"])
        item2_path_indices = get_sorted_indices(["item 2 path", "item 2 file", "item 2 document", "item 2 source file"])
        generic_path_indices = get_sorted_indices(["path", "file", "document"], exclude=["grid", "image", "name", "id", "type"])

        name_idx = name_indices[0] if name_indices else 1
        status_idx = status_indices[0] if status_indices else 2
        date_idx = date_indices[0] if date_indices else 4
        id1_idx = item1_id_indices[0] if item1_id_indices else (generic_id_indices[0] if len(generic_id_indices) > 0 else 5)
        id2_idx = item2_id_indices[0] if item2_id_indices else (generic_id_indices[1] if len(generic_id_indices) > 1 else 10)
        path1_idx = item1_path_indices[0] if item1_path_indices else (generic_path_indices[0] if len(generic_path_indices) > 0 else 7)
        path2_idx = item2_path_indices[0] if item2_path_indices else (generic_path_indices[1] if len(generic_path_indices) > 1 else 12)

        self.status_column_index = status_idx
        self.clash_data = []
        self.clash_lookup = {}
        self.file_options = set()

        max_required_idx = max([name_idx, status_idx, date_idx, id1_idx, path1_idx, id2_idx, path2_idx])

        for full_tr_index, tr_match in data_rows:
            row_html = tr_match.group(0)
            tds = td_pattern.findall(row_html)
            tds = ["" if cell is None else cell for cell in tds]
            if len(tds) <= max_required_idx:
                continue

            item1_id = extract_element_identifier(tds[id1_idx])
            item2_id = extract_element_identifier(tds[id2_idx])
            item1_file = extract_filename(tds[path1_idx])
            item2_file = extract_filename(tds[path2_idx])
            if not item1_id and not item2_id:
                continue

            img_path = extract_image_reference(row_html)
            item = ClashItem(
                row_key="row-{0}".format(len(self.clash_data)),
                row_html_index=full_tr_index,
                name=clean_html_text(tds[name_idx]),
                status=clean_html_text(tds[status_idx]),
                date=clean_html_text(tds[date_idx]),
                item1_id=item1_id,
                item1_file=item1_file,
                item2_id=item2_id,
                item2_file=item2_file,
                img_rel_path=img_path,
            )
            item.set_display_context(self.selected_nwc_file)
            self.clash_data.append(item)
            self.clash_lookup[item.RowKey] = item

            if item.Item1_File and item.Item1_File != "Unknown File":
                self.file_options.add(item.Item1_File)
            if item.Item2_File and item.Item2_File != "Unknown File":
                self.file_options.add(item.Item2_File)

        if not self.clash_data:
            fallback_layouts = [
                {"name": 1, "status": 2, "date": 6, "id1": 8, "path1": 10, "id2": 13, "path2": 15},
                {"name": 1, "status": 2, "date": 6, "id1": 8, "path1": 11, "id2": 13, "path2": 16},
            ]

            for layout in fallback_layouts:
                fallback_items = []
                fallback_files = set()
                max_index = max(layout.values())

                for full_tr_index, tr_match in table_rows:
                    row_html = tr_match.group(0)
                    tds = td_pattern.findall(row_html)
                    tds = ["" if cell is None else cell for cell in tds]
                    if len(tds) <= max_index:
                        continue

                    item1_id = extract_element_identifier(tds[layout["id1"]])
                    item2_id = extract_element_identifier(tds[layout["id2"]])
                    item1_file = extract_filename(tds[layout["path1"]])
                    item2_file = extract_filename(tds[layout["path2"]])
                    name = clean_html_text(tds[layout["name"]])
                    status = clean_html_text(tds[layout["status"]])
                    date = clean_html_text(tds[layout["date"]])

                    if not item1_id or not item2_id:
                        continue
                    if not name or name.lower() in ["clash name", "name"]:
                        continue
                    if item1_file == "Unknown File" and item2_file == "Unknown File":
                        continue

                    item = ClashItem(
                        row_key="row-{0}".format(len(fallback_items)),
                        row_html_index=full_tr_index,
                        name=name,
                        status=status,
                        date=date,
                        item1_id=item1_id,
                        item1_file=item1_file,
                        item2_id=item2_id,
                        item2_file=item2_file,
                        img_rel_path=extract_image_reference(row_html),
                    )
                    item.set_display_context(self.selected_nwc_file)
                    fallback_items.append(item)

                    if item1_file != "Unknown File":
                        fallback_files.add(item1_file)
                    if item2_file != "Unknown File":
                        fallback_files.add(item2_file)

                if fallback_items:
                    self.clash_data = fallback_items
                    self.clash_lookup = dict((item.RowKey, item) for item in fallback_items)
                    self.file_options = fallback_files
                    self.status_column_index = layout["status"]
                    break

        self.original_statuses = dict((item.RowKey, item.Status) for item in self.clash_data)

    def ShowInView_Click(self):
        if not self.selected_element_id:
            forms.alert("Please select a clash from the list first.")
            return

        doc = revit.doc
        uidoc = revit.uidoc
        clash_item = self.get_selected_clash_item()
        source_file = self.get_active_source_file(clash_item)
        target = self.resolve_element_target(self.selected_element_id, source_file)

        if not target:
            forms.alert("Element not found in current model or linked model.\nID: {0}".format(self.selected_element_id))
            return

        target_view = self.get_target_3d_view(doc)
        if not target_view:
            forms.alert("No suitable 3D View found.")
            return

        transaction = None
        try:
            transaction = DB.Transaction(doc, "Clash Viewer Section Box")
            transaction.Start()
            self.clear_highlight_overrides(doc)
            self.clear_legacy_temporary_graphics(doc)
            self.apply_section_box_to_targets(target_view, [target])
            transaction.Commit()

            if doc.ActiveView.Id != target_view.Id:
                uidoc.RequestViewChange(target_view)

            selection_ids = System.Collections.Generic.List[DB.ElementId]()
            selection_ids.Add(target.HostElementId)
            uidoc.Selection.SetElementIds(selection_ids)
            uidoc.ShowElements(target.HostElementId)
        except Exception as exc:
            if transaction and transaction.GetStatus() == DB.TransactionStatus.Started:
                transaction.RollBack()
            forms.alert("Error processing view: " + str(exc))

    def HighlightInView_Click(self):
        clash_item = self.get_selected_clash_item()
        if not clash_item:
            forms.alert("Please select a clash from the list first.")
            return

        doc = revit.doc
        uidoc = revit.uidoc
        target_view = self.get_named_highlight_view(doc)

        clash_targets = []
        highlight_targets = []
        missing_ids = []
        clash_sources = [clash_item.Item1_File, clash_item.Item2_File]
        clash_ids = [clash_item.Item1_ID, clash_item.Item2_ID]
        for index, element_id in enumerate(clash_ids):
            target = self.resolve_element_target(element_id, clash_sources[index])
            if target:
                clash_targets.append(target)
                highlight_targets.append((target, index))
            else:
                missing_ids.append(to_text(element_id))

        if not clash_targets:
            forms.alert(
                "Could not find clash elements in the current model.\nIDs: {0}, {1}".format(
                    clash_item.Item1_ID,
                    clash_item.Item2_ID,
                )
            )
            return

        transaction = None
        try:
            transaction = DB.Transaction(doc, "Clash Viewer Highlight")
            transaction.Start()

            self.clear_highlight_overrides(doc)
            self.clear_legacy_temporary_graphics(doc)
            target_view = self.ensure_highlight_view(doc, target_view)
            self.apply_section_box_to_targets(target_view, clash_targets)
            excluded_element_ids = set()
            for target in clash_targets:
                excluded_element_ids.add(target.HostElementId.IntegerValue)

            self.apply_dim_overrides(target_view, excluded_element_ids)
            self.apply_clash_highlight_overrides(target_view, highlight_targets)

            transaction.Commit()

            if doc.ActiveView.Id != target_view.Id:
                uidoc.RequestViewChange(target_view)

            selection_ids = System.Collections.Generic.List[DB.ElementId]()
            added_selection_ids = set()
            for target in clash_targets:
                host_id = target.HostElementId
                if host_id.IntegerValue in added_selection_ids:
                    continue
                added_selection_ids.add(host_id.IntegerValue)
                selection_ids.Add(host_id)

            uidoc.Selection.SetElementIds(selection_ids)
            uidoc.ShowElements(selection_ids)

            if missing_ids:
                forms.alert(
                    "Highlighted available clash elements.\nMissing IDs in current model: {0}".format(
                        ", ".join(missing_ids)
                    ),
                    title="Partial Highlight",
                )
        except Exception as exc:
            if transaction and transaction.GetStatus() == DB.TransactionStatus.Started:
                transaction.RollBack()
            forms.alert("Error highlighting clash: " + str(exc))

    def get_selected_clash_item(self):
        if not self.selected_row_key:
            return None
        return self.clash_lookup.get(self.selected_row_key)

    def get_active_source_file(self, clash_item):
        if not clash_item:
            return ""
        if clash_item.ActiveSide == 2:
            return clash_item.Item2_File
        return clash_item.Item1_File

    def get_model_key(self, value):
        text_value = to_text(value).strip()
        if not text_value:
            return ""
        text_value = text_value.split(":", 1)[0].strip()
        text_value = text_value.replace("\\", "/")
        basename = os.path.basename(text_value)
        stem = os.path.splitext(basename)[0]
        return stem.lower()

    def get_candidate_link_instances(self, doc, source_file=None):
        link_instances = list(DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))
        if not source_file:
            return link_instances

        source_key = self.get_model_key(source_file)
        matched_instances = []
        for link_instance in link_instances:
            try:
                link_doc = link_instance.GetLinkDocument()
            except Exception:
                link_doc = None

            candidate_keys = [self.get_model_key(link_instance.Name)]
            if link_doc:
                candidate_keys.append(self.get_model_key(link_doc.Title))
                candidate_keys.append(self.get_model_key(link_doc.PathName))

            if source_key and source_key in candidate_keys:
                matched_instances.append(link_instance)

        if matched_instances:
            return matched_instances
        return link_instances

    def resolve_element_target(self, identifier, source_file=None):
        doc = revit.doc
        identifier = to_text(identifier).strip()
        if not identifier:
            return None

        numeric_id = None
        try:
            numeric_id = DB.ElementId(int(identifier))
        except Exception:
            numeric_id = None

        host_element = None
        if numeric_id:
            try:
                host_element = doc.GetElement(numeric_id)
            except Exception:
                host_element = None

        if not host_element:
            try:
                host_element = doc.GetElement(identifier)
            except Exception:
                host_element = None

        if host_element:
            return ResolvedElementTarget(host_element, source_file=source_file)

        for link_instance in self.get_candidate_link_instances(doc, source_file):
            try:
                link_doc = link_instance.GetLinkDocument()
            except Exception:
                link_doc = None
            if not link_doc:
                continue

            link_element = None
            if numeric_id:
                try:
                    link_element = link_doc.GetElement(numeric_id)
                except Exception:
                    link_element = None
            if not link_element:
                try:
                    link_element = link_doc.GetElement(identifier)
                except Exception:
                    link_element = None
            if link_element:
                return ResolvedElementTarget(
                    link_element,
                    source_file=source_file,
                    link_instance=link_instance,
                    link_document=link_doc,
                )

        return None

    def get_target_3d_view(self, doc):
        if isinstance(doc.ActiveView, DB.View3D) and not doc.ActiveView.IsTemplate:
            return doc.ActiveView

        views = list(DB.FilteredElementCollector(doc).OfClass(DB.View3D))
        for view in views:
            if view.Name == "{3D}" and not view.IsTemplate:
                return view
        for view in views:
            if not view.IsTemplate:
                return view
        return None

    def get_named_highlight_view(self, doc):
        views = list(DB.FilteredElementCollector(doc).OfClass(DB.View3D))
        for view in views:
            if not view.IsTemplate and view.Name == self.highlight_view_name:
                return view
        return None

    def ensure_highlight_view(self, doc, existing_view=None):
        if existing_view and not existing_view.IsTemplate:
            return existing_view

        view_family_type = None
        for candidate in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
            if candidate.ViewFamily == DB.ViewFamily.ThreeDimensional:
                view_family_type = candidate
                break

        if not view_family_type:
            raise Exception("No 3D view type available for highlight view.")

        target_view = DB.View3D.CreateIsometric(doc, view_family_type.Id)
        target_view.Name = self.highlight_view_name
        return target_view

    def get_element_bounding_box(self, element, view):
        bbox = None
        try:
            bbox = element.get_BoundingBox(view)
        except Exception:
            bbox = None

        if not bbox:
            try:
                bbox = element.get_BoundingBox(None)
            except Exception:
                bbox = None
        return bbox

    def transform_bounding_box(self, bbox, transform):
        corners = [
            DB.XYZ(bbox.Min.X, bbox.Min.Y, bbox.Min.Z),
            DB.XYZ(bbox.Min.X, bbox.Min.Y, bbox.Max.Z),
            DB.XYZ(bbox.Min.X, bbox.Max.Y, bbox.Min.Z),
            DB.XYZ(bbox.Min.X, bbox.Max.Y, bbox.Max.Z),
            DB.XYZ(bbox.Max.X, bbox.Min.Y, bbox.Min.Z),
            DB.XYZ(bbox.Max.X, bbox.Min.Y, bbox.Max.Z),
            DB.XYZ(bbox.Max.X, bbox.Max.Y, bbox.Min.Z),
            DB.XYZ(bbox.Max.X, bbox.Max.Y, bbox.Max.Z),
        ]
        transformed = [transform.OfPoint(corner) for corner in corners]
        host_bbox = DB.BoundingBoxXYZ()
        host_bbox.Min = DB.XYZ(
            min(point.X for point in transformed),
            min(point.Y for point in transformed),
            min(point.Z for point in transformed),
        )
        host_bbox.Max = DB.XYZ(
            max(point.X for point in transformed),
            max(point.Y for point in transformed),
            max(point.Z for point in transformed),
        )
        return host_bbox

    def get_target_bounding_box(self, target, view):
        if not target.IsLinked:
            return self.get_element_bounding_box(target.Element, view)

        bbox = self.get_element_bounding_box(target.Element, None)
        if not bbox:
            return None
        return self.transform_bounding_box(bbox, target.LinkInstance.GetTransform())

    def apply_section_box_to_targets(self, target_view, targets, offset=1.6):
        boxes = []
        for target in targets:
            bbox = self.get_target_bounding_box(target, target_view)
            if bbox:
                boxes.append(bbox)

        if not boxes:
            raise Exception("Selected clash elements do not have visible geometry.")

        min_x = min(box.Min.X for box in boxes)
        min_y = min(box.Min.Y for box in boxes)
        min_z = min(box.Min.Z for box in boxes)
        max_x = max(box.Max.X for box in boxes)
        max_y = max(box.Max.Y for box in boxes)
        max_z = max(box.Max.Z for box in boxes)

        section_box = DB.BoundingBoxXYZ()
        section_box.Min = DB.XYZ(min_x - offset, min_y - offset, min_z - offset)
        section_box.Max = DB.XYZ(max_x + offset, max_y + offset, max_z + offset)
        target_view.SetSectionBox(section_box)
        target_view.IsSectionBoxActive = True

    def clear_legacy_temporary_graphics(self, doc):
        if not hasattr(DB, "TemporaryGraphicsManager"):
            return

        try:
            graphics_manager = DB.TemporaryGraphicsManager.GetTemporaryGraphicsManager(doc)
            graphics_manager.Clear()
        except Exception:
            pass

    def clear_highlight_overrides(self, doc):
        if self.highlighted_view_id is None:
            return

        previous_view = doc.GetElement(DB.ElementId(self.highlighted_view_id))
        if previous_view:
            reset_settings = DB.OverrideGraphicSettings()

            for category_id_int in self.highlighted_category_ids:
                try:
                    previous_view.SetCategoryOverrides(DB.ElementId(category_id_int), reset_settings)
                except Exception:
                    pass

            for element_id_int in self.highlighted_element_ids:
                try:
                    previous_view.SetElementOverrides(DB.ElementId(element_id_int), reset_settings)
                except Exception:
                    pass

        self.highlighted_view_id = None
        self.highlighted_category_ids = []
        self.highlighted_element_ids = []

    def ensure_link_uses_host_view(self, target_view, link_instance_id):
        if not hasattr(DB, "RevitLinkGraphicsSettings") or not hasattr(DB, "LinkVisibility"):
            return

        try:
            settings = DB.RevitLinkGraphicsSettings()
            settings.LinkVisibilityType = DB.LinkVisibility.ByHostView
            target_view.SetLinkOverrides(link_instance_id, settings)
        except Exception:
            pass

    def apply_dim_overrides(self, target_view, excluded_element_ids=None):
        doc = target_view.Document
        excluded_element_ids = set(excluded_element_ids or [])
        dim_settings = DB.OverrideGraphicSettings()

        if hasattr(dim_settings, "SetSurfaceTransparency"):
            dim_settings.SetSurfaceTransparency(85)
        if hasattr(dim_settings, "SetHalftone"):
            dim_settings.SetHalftone(True)
        if hasattr(dim_settings, "SetProjectionLineColor"):
            dim_settings.SetProjectionLineColor(DB.Color(150, 150, 150))

        overridden_element_ids = []
        collector = DB.FilteredElementCollector(doc, target_view.Id).WhereElementIsNotElementType()
        for element in collector:
            try:
                if not element or not element.Category:
                    continue
                if isinstance(element, DB.RevitLinkInstance):
                    continue
                if element.Id.IntegerValue in excluded_element_ids:
                    continue
                if element.Category.CategoryType != DB.CategoryType.Model:
                    continue
                target_view.SetElementOverrides(element.Id, dim_settings)
                overridden_element_ids.append(element.Id.IntegerValue)
            except Exception:
                continue

        for link_instance in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
            try:
                if not link_instance:
                    continue
                if link_instance.Id.IntegerValue in excluded_element_ids:
                    continue
                self.ensure_link_uses_host_view(target_view, link_instance.Id)
                target_view.SetElementOverrides(link_instance.Id, dim_settings)
                overridden_element_ids.append(link_instance.Id.IntegerValue)
            except Exception:
                continue

        self.highlighted_view_id = target_view.Id.IntegerValue
        self.highlighted_category_ids = []
        self.highlighted_element_ids = overridden_element_ids

    def get_solid_fill_pattern_id(self, doc):
        if self.solid_fill_pattern_id and self.solid_fill_pattern_id != DB.ElementId.InvalidElementId:
            existing = doc.GetElement(self.solid_fill_pattern_id)
            if existing:
                return self.solid_fill_pattern_id

        collector = DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
        for pattern in collector:
            try:
                fill_pattern = pattern.GetFillPattern()
                if fill_pattern and fill_pattern.IsSolidFill:
                    self.solid_fill_pattern_id = pattern.Id
                    return self.solid_fill_pattern_id
            except Exception:
                continue

        self.solid_fill_pattern_id = DB.ElementId.InvalidElementId
        return self.solid_fill_pattern_id

    def build_highlight_override(self, doc, color):
        settings = DB.OverrideGraphicSettings()
        solid_fill_id = self.get_solid_fill_pattern_id(doc)

        if hasattr(settings, "SetHalftone"):
            settings.SetHalftone(False)
        if hasattr(settings, "SetSurfaceTransparency"):
            settings.SetSurfaceTransparency(0)
        if hasattr(settings, "SetProjectionLineColor"):
            settings.SetProjectionLineColor(color)
        if hasattr(settings, "SetProjectionLineWeight"):
            settings.SetProjectionLineWeight(6)

        if solid_fill_id and solid_fill_id != DB.ElementId.InvalidElementId:
            if hasattr(settings, "SetSurfaceForegroundPatternId"):
                settings.SetSurfaceForegroundPatternId(solid_fill_id)
            if hasattr(settings, "SetSurfaceForegroundPatternColor"):
                settings.SetSurfaceForegroundPatternColor(color)
            if hasattr(settings, "SetCutForegroundPatternId"):
                settings.SetCutForegroundPatternId(solid_fill_id)
            if hasattr(settings, "SetCutForegroundPatternColor"):
                settings.SetCutForegroundPatternColor(color)

        return settings

    def apply_clash_highlight_overrides(self, target_view, highlight_targets):
        doc = target_view.Document
        highlight_colors = [
            DB.Color(220, 30, 30),
            DB.Color(0, 200, 0),
        ]

        for target, color_index in highlight_targets[:2]:
            color = highlight_colors[min(color_index, len(highlight_colors) - 1)]
            override_id = target.HostElementId
            if target.IsLinked:
                self.ensure_link_uses_host_view(target_view, override_id)
            target_view.SetElementOverrides(override_id, self.build_highlight_override(doc, color))
            self.highlighted_element_ids.append(override_id.IntegerValue)

    def UpdateReport_Click(self):
        if not self.current_file_path or not self.clash_data:
            return

        changed_items = [item for item in self.clash_data if self.original_statuses.get(item.RowKey) != item.Status]
        if not changed_items:
            forms.alert("No status changes to save.", title="No Changes")
            return

        try:
            with io.open(self.current_file_path, "r", encoding="utf-8") as report_file:
                content = report_file.read()

            tr_matches = list(re.finditer(r"<tr.*?>.*?</tr>", content, re.DOTALL | re.IGNORECASE))
            row_updates = {}
            for item in changed_items:
                if item.RowHtmlIndex >= len(tr_matches):
                    continue
                original_row = tr_matches[item.RowHtmlIndex].group(0)
                row_updates[item.RowHtmlIndex] = self.replace_table_cell(original_row, self.status_column_index, item.Status)

            if not row_updates:
                forms.alert("Could not map clash rows back to the report.", title="Save Failed")
                return

            rebuilt_parts = []
            last_end = 0
            for row_index, tr_match in enumerate(tr_matches):
                start, end = tr_match.span()
                rebuilt_parts.append(content[last_end:start])
                rebuilt_parts.append(row_updates.get(row_index, tr_match.group(0)))
                last_end = end
            rebuilt_parts.append(content[last_end:])
            updated_content = "".join(rebuilt_parts)

            with io.open(self.current_file_path, "w", encoding="utf-8") as report_file:
                report_file.write(updated_content)

            self.original_statuses = dict((item.RowKey, item.Status) for item in self.clash_data)
            forms.alert("Report saved successfully!", title="Saved")
        except Exception as exc:
            forms.alert("Failed to save: {0}".format(str(exc)))

    def replace_table_cell(self, row_html, cell_index, new_value):
        td_matches = list(re.finditer(r"<td\b([^>]*)>(.*?)</td\s*>", row_html, re.DOTALL | re.IGNORECASE))
        if cell_index >= len(td_matches):
            return row_html

        target_match = td_matches[cell_index]
        attrs = target_match.group(1) or ""
        replacement = "<td{0}>{1}</td>".format(attrs, escape_html(to_text(new_value)))
        start, end = target_match.span()
        return row_html[:start] + replacement + row_html[end:]


def to_text(value):
    if value is None:
        return u""
    if isinstance(value, text_type):
        return value
    if isinstance(value, System.String):
        return text_type(value)
    if isinstance(value, binary_types):
        try:
            return bytes(value).decode("utf-8", "ignore")
        except Exception:
            return text_type(value)
    try:
        return value.decode("utf-8", "ignore")
    except Exception:
        return text_type(value)


def url_unquote_unicode(value):
    value = to_text(value)
    if not value:
        return u""

    try:
        return to_text(System.Uri.UnescapeDataString(value.replace("+", "%20")))
    except Exception:
        try:
            decoded = unquote(value)
        except Exception:
            return value

        if isinstance(decoded, binary_types):
            try:
                return decoded.decode("utf-8")
            except Exception:
                return decoded.decode("latin-1", "ignore")
        return to_text(decoded)


def normalize_path(path_value):
    return to_text(path_value).replace("/", os.sep).replace("\\", os.sep).replace(u"\xa0", u" ").strip()


def resolve_image_reference(base_folder, image_ref):
    image_ref = to_text(image_ref).strip().strip("\"'")
    if not image_ref:
        return u""

    image_ref = image_ref.replace("&amp;", "&")
    image_ref = url_unquote_unicode(image_ref)

    if image_ref.startswith("data:"):
        return image_ref

    if image_ref.lower().startswith("file:///"):
        image_ref = image_ref[8:]
    elif image_ref.lower().startswith("file://"):
        image_ref = image_ref[7:]

    if re.match(r'^[a-zA-Z]:[\\/]', image_ref) or image_ref.startswith('\\'):
        return os.path.normpath(image_ref.replace('/', os.sep))

    normalized_rel = posixpath.normpath(image_ref.replace('\\', '/'))
    normalized_rel = normalized_rel.lstrip('/')
    if normalized_rel and normalized_rel != '.':
        return os.path.normpath(os.path.join(base_folder, normalized_rel.replace('/', os.sep)))

    return os.path.normpath(os.path.join(base_folder, ntpath.basename(image_ref)))


def extract_image_reference(row_html):
    matches = re.findall(r'(?:src|href)=["\'](.*?)["\']', row_html, re.IGNORECASE)
    if not matches:
        return u""

    def score_image_ref(image_ref, index):
        candidate = to_text(image_ref).strip()
        candidate_lower = candidate.lower()
        score = index

        if candidate_lower.startswith("data:image/"):
            return score + 1000
        if any(token in candidate_lower for token in ["clash", "snapshot", "viewpoint", "preview", "image"]):
            score += 200
        if re.search(r'\.(png|jpe?g|gif|bmp|webp)(?:$|[?#])', candidate_lower):
            score += 500
        if re.search(r'\.(svg)(?:$|[?#])', candidate_lower):
            score += 150
        if re.search(r'\.(css|js)(?:$|[?#])', candidate_lower):
            score -= 500
        if any(token in candidate_lower for token in ["icon", "spacer", "blank", "logo", "bullet", "sort"]):
            score -= 150
        return score

    best_match = max(enumerate(matches), key=lambda item: score_image_ref(item[1], item[0]))
    return to_text(best_match[1])


def clean_html_text(text):
    clean = re.sub(r"<.*?>", "", to_text(text))
    clean = clean.replace("&nbsp;", " ")
    clean = clean.replace("&gt;", ">")
    clean = clean.replace("&lt;", "<")
    clean = clean.replace("&amp;", "&")
    clean = clean.strip()
    clean = clean.replace("Element ID", "").replace("GUID", "").replace(":", "").strip()
    return clean


def extract_element_identifier(raw_value):
    normalized = clean_html_text(raw_value)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return ""

    match = re.search(r"(?:element\s*id|item\s*id|guid)\s*:?\s*([A-Za-z0-9_-]+)", normalized, re.IGNORECASE)
    if match:
        return match.group(1).strip()

    match = re.search(r"([0-9]{3,})", normalized)
    if match:
        return match.group(1).strip()

    return normalized


def extract_filename(path_str):
    normalized = re.sub(r"\s+", " ", to_text(path_str)).strip()
    if not normalized:
        return "Unknown File"

    match = re.search(r"File\s*>\s*File\s*>\s*([^>]+?\.(?:nwc|nwd|rvt|ifc))(?=\s*>|$)", normalized, re.IGNORECASE)
    if match:
        return match.group(1).strip()

    match = re.search(r"([^\\/<>]+\.(?:nwc|nwd|rvt|ifc))", normalized, re.IGNORECASE)
    if match:
        return match.group(1).strip()

    return "Unknown File"


def escape_html(value):
    text = to_text(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


if __name__ == "__main__":
    try:
        app = ModernWebView()
        app.ShowDialog()
    except Exception:
        forms.alert(traceback.format_exc(), title="Script Startup Error")
































