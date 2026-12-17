# -*- coding: utf-8 -*-
__title__ = "AI\nGrid"
import os
import tempfile
import base64
import json
import re
import hashlib
import requests
from pyrevit import forms, revit, DB, script

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None
    ImageChops = None

# --- CONFIGURATION ---
OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "gemma4" 
SUPPORTED_FILE_FILTER = 'Image Files (*.png;*.jpg;*.jpeg)|*.png;*.jpg;*.jpeg'
AI_CACHE_DIR = os.path.join(tempfile.gettempdir(), "duong_tools_ai_grid_cache")
RENDER_CACHE_DIR = os.path.join(AI_CACHE_DIR, "rendered_inputs")

try:
    string_types = (basestring,)
except NameError:
    string_types = (str, bytes)

try:
    text_type = unicode
except NameError:
    text_type = str

# --- WPF UI (XAML) ---
XAML_UI = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="AI BIM Setup - Duong Tools" Width="480" Height="280" WindowStartupLocation="CenterScreen" ResizeMode="NoResize">
    <StackPanel Margin="20">
        <TextBlock Text="AI PROJECT ARCHITECT" FontWeight="Bold" FontSize="16" Margin="0,0,0,15" Foreground="#333333"/>
        
        <Grid Margin="0,0,0,12">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="150"/>
                <ColumnDefinition Width="*"/>
            </Grid.ColumnDefinitions>
            <Button Name="btnPlan" Content="📂 Load Floor Plan" Height="32" Grid.Column="0" Background="#F0F0F0"/>
            <TextBlock Name="txtPlan" Text="Waiting for plan image..." VerticalAlignment="Center" Grid.Column="1" Margin="10,0,0,0" Foreground="#888888" TextTrimming="CharacterEllipsis"/>
        </Grid>

        <Grid Margin="0,0,0,20">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="150"/>
                <ColumnDefinition Width="*"/>
            </Grid.ColumnDefinitions>
            <Button Name="btnElev" Content="📂 Load Elevation" Height="32" Grid.Column="0" Background="#F0F0F0"/>
            <TextBlock Name="txtElev" Text="Waiting for elevation image..." VerticalAlignment="Center" Grid.Column="1" Margin="10,0,0,0" Foreground="#888888" TextTrimming="CharacterEllipsis"/>
        </Grid>

        <Button Name="btnRun" Content="🚀 GENERATE MODEL STRUCTURE" Height="45" FontWeight="Bold" Background="#0078D7" Foreground="White" BorderThickness="0"/>
    </StackPanel>
</Window>
"""

class AIProjectWindow(forms.WPFWindow):
    def __init__(self, xaml_path):
        forms.WPFWindow.__init__(self, xaml_path)
        self.plan_path = None
        self.elev_path = None
        self.is_run = False
        self.btnPlan.Click += self.load_plan
        self.btnElev.Click += self.load_elev
        self.btnRun.Click += self.run_process

    def load_plan(self, sender, args):
        path = forms.pick_file(files_filter=SUPPORTED_FILE_FILTER, title="Select Floor Plan")
        if path:
            self.plan_path = path
            self.txtPlan.Text = os.path.basename(path)

    def load_elev(self, sender, args):
        path = forms.pick_file(files_filter=SUPPORTED_FILE_FILTER, title="Select Elevation")
        if path:
            self.elev_path = path
            self.txtElev.Text = os.path.basename(path)

    def run_process(self, sender, args):
        self.is_run = True
        self.Close()

def image_to_base64(path):
    with open(path, "rb") as f: return base64.b64encode(f.read()).decode('utf-8')

def ensure_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path)
    return path

def compute_file_signature(path):
    stat = os.stat(path)
    signature = u"{0}|{1}|{2}".format(os.path.abspath(path), int(stat.st_size), int(stat.st_mtime))
    return hashlib.md5(signature.encode("utf-8")).hexdigest()

def autocrop_image_whitespace(image_path, padding=40):
    if Image is None or ImageChops is None:
        return image_path
    try:
        img = Image.open(image_path).convert("RGB")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        diff = ImageChops.difference(img, bg)
        bbox = diff.getbbox()
        if not bbox:
            return image_path

        left = max(bbox[0] - padding, 0)
        top = max(bbox[1] - padding, 0)
        right = min(bbox[2] + padding, img.size[0])
        bottom = min(bbox[3] + padding, img.size[1])
        cropped = img.crop((left, top, right, bottom))
        cropped.save(image_path)
    except:
        pass
    return image_path

def create_image_crop(source_path, suffix, crop_box):
    if Image is None:
        return None
    ensure_dir(RENDER_CACHE_DIR)
    crop_key = compute_file_signature(source_path)
    output_path = os.path.join(RENDER_CACHE_DIR, "{0}_{1}.png".format(crop_key, suffix))
    try:
        img = Image.open(source_path).convert("RGB")
        cropped = img.crop(crop_box)
        cropped.save(output_path)
        return output_path
    except:
        return None

def create_grid_label_crops(image_path):
    if Image is None:
        return {}
    try:
        img = Image.open(image_path).convert("RGB")
        width, height = img.size
        top_h = max(int(height * 0.22), 400)
        bottom_h = max(int(height * 0.24), 450)
        side_w = max(int(width * 0.18), 280)

        crops = {
            "top": (0, 0, width, min(top_h, height)),
            "bottom": (0, max(height - bottom_h, 0), width, height),
            "left": (0, 0, min(side_w, width), height),
            "right": (max(width - side_w, 0), 0, width, height),
        }

        output = {}
        for key, box in crops.items():
            crop_path = create_image_crop(image_path, "grid_" + key, box)
            if crop_path and os.path.exists(crop_path):
                output[key] = crop_path
        return output
    except:
        return {}

def to_text(value):
    if value is None:
        return u""
    if isinstance(value, text_type):
        return value
    try:
        if isinstance(value, bytes):
            return value.decode("utf-8", "ignore")
    except:
        pass
    try:
        return text_type(value)
    except:
        return u"%s" % value

def extract_json_object(raw_text):
    text = to_text(raw_text).strip()
    if not text:
        return None
    start = text.find('{')
    end = text.rfind('}')
    if start == -1 or end == -1 or end <= start:
        return None
    snippet = text[start:end + 1]
    try:
        return json.loads(snippet)
    except:
        return None

def normalize_grid_name(raw_name):
    name = to_text(raw_name).strip()
    if not name:
        return u""

    name = name.replace(u"\u2013", "-").replace(u"\u2014", "-")
    name = re.sub(r'^[\s"\']+|[\s"\',;:]+$', '', name)
    name = re.sub(r'^(grid|axis|truc)\s*[:#-]*\s*', '', name, flags=re.IGNORECASE)
    name = re.sub(r'^\(([^()]+)\)$', r'\1', name)
    name = re.sub(r'\s*([\-./])\s*', r'\1', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name

def normalize_distance_mm(raw_value):
    if isinstance(raw_value, (int, float)):
        return max(float(raw_value), 0.0)

    text = to_text(raw_value).strip()
    if not text:
        return 0.0

    text = re.sub(r'[^0-9,.\-]', '', text)
    if not text:
        return 0.0

    if text.count('.') > 1:
        text = text.replace('.', '')
    elif text.count('.') == 1 and text.count(',') == 0:
        left, right = text.split('.', 1)
        if left.isdigit() and right.isdigit() and len(right) == 3:
            text = left + right

    if text.count(',') >= 1:
        text = text.replace(',', '')

    try:
        return max(float(text), 0.0)
    except:
        return 0.0

def repair_suspicious_grid_distances(axis_data):
    if not axis_data:
        return axis_data

    non_zero = [float(item.get('distance_from_previous_mm', 0)) for item in axis_data[1:]]
    non_zero = [value for value in non_zero if value > 0]
    if len(non_zero) < 4:
        return axis_data

    # OCR/vision sometimes drops one trailing zero from repeated 10000 dimensions.
    if all(abs(value - 1000.0) < 0.1 for value in non_zero):
        repaired = []
        for idx, item in enumerate(axis_data):
            new_item = dict(item)
            if idx > 0:
                new_item['distance_from_previous_mm'] = 10000.0
            repaired.append(new_item)
        return repaired

    return axis_data

def normalize_grid_axis(axis_data):
    if not isinstance(axis_data, list):
        return []

    normalized = []
    seen_names = set()

    for idx, item in enumerate(axis_data):
        if not isinstance(item, dict):
            continue

        raw_name = item.get('name', item.get('label_text_exact', item.get('label', '')))
        name = normalize_grid_name(raw_name)
        if not name or name in seen_names:
            continue

        distance_mm = normalize_distance_mm(item.get('distance_from_previous_mm', 0))
        if idx == 0:
            distance_mm = 0.0

        normalized.append({
            "name": name,
            "distance_from_previous_mm": distance_mm
        })
        seen_names.add(name)

    return repair_suspicious_grid_distances(normalized)

def normalize_grid_payload(data):
    if not isinstance(data, dict):
        return None
    return {
        "vertical": normalize_grid_axis(data.get('vertical', [])),
        "horizontal": normalize_grid_axis(data.get('horizontal', []))
    }

def normalize_label_payload(data):
    if not isinstance(data, dict):
        return None
    labels = data.get('labels', [])
    if not isinstance(labels, list):
        return None

    normalized = []
    seen = set()
    for raw_name in labels:
        name = normalize_grid_name(raw_name)
        if not name or name in seen:
            continue
        normalized.append(name)
        seen.add(name)
    return {"labels": normalized}

def get_axis_prefix_score(labels):
    score = 0
    for label in labels:
        if re.search(r'[A-Za-z]+[0-9]+', label):
            score += 3
        elif re.search(r'[A-Za-z]+', label):
            score += 1
    return score

def choose_best_label_list(*label_lists):
    candidates = []
    for labels in label_lists:
        if labels:
            unique = []
            seen = set()
            for label in labels:
                if label not in seen:
                    unique.append(label)
                    seen.add(label)
            candidates.append(unique)

    if not candidates:
        return []

    candidates.sort(key=lambda labels: (len(labels), get_axis_prefix_score(labels)), reverse=True)
    return candidates[0]

def infer_typical_distance(axis_data):
    values = [float(item.get('distance_from_previous_mm', 0)) for item in axis_data[1:]]
    values = [value for value in values if value > 0]
    if not values:
        return 10000.0

    rounded = {}
    for value in values:
        key = round(value, 3)
        rounded[key] = rounded.get(key, 0) + 1
    best_key = max(rounded, key=lambda key: rounded[key])
    return float(best_key)

def rebuild_axis_from_labels(existing_axis, labels):
    if not labels:
        return existing_axis

    typical_distance = infer_typical_distance(existing_axis)
    rebuilt = []
    for idx, label in enumerate(labels):
        if idx < len(existing_axis):
            distance_mm = float(existing_axis[idx].get('distance_from_previous_mm', 0))
        elif idx == 0:
            distance_mm = 0.0
        else:
            distance_mm = typical_distance
        if idx == 0:
            distance_mm = 0.0
        rebuilt.append({
            "name": label,
            "distance_from_previous_mm": distance_mm
        })
    return repair_suspicious_grid_distances(rebuilt)

def merge_grid_label_results(base_data, top_labels=None, bottom_labels=None, left_labels=None, right_labels=None):
    if not isinstance(base_data, dict):
        base_data = {"vertical": [], "horizontal": []}

    horizontal_labels = choose_best_label_list(top_labels, bottom_labels)
    vertical_labels = choose_best_label_list(left_labels, right_labels)

    vertical_axis = rebuild_axis_from_labels(base_data.get("vertical", []), horizontal_labels)
    horizontal_axis = rebuild_axis_from_labels(base_data.get("horizontal", []), vertical_labels)

    return {
        "vertical": vertical_axis,
        "horizontal": horizontal_axis
    }

def has_meaningful_ai_data(data):
    if data is None:
        return False
    if isinstance(data, dict):
        vertical = data.get('vertical')
        horizontal = data.get('horizontal')
        if isinstance(vertical, list) and isinstance(horizontal, list):
            return bool(vertical or horizontal)

        levels = data.get('levels')
        gl_equation = data.get('gl_equation')
        if isinstance(levels, list):
            return bool(levels or gl_equation)

    return True

def load_cached_ai_result(cache_key):
    ensure_dir(AI_CACHE_DIR)
    cache_path = os.path.join(AI_CACHE_DIR, cache_key + ".json")
    if not os.path.exists(cache_path):
        return None
    try:
        with open(cache_path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
            if has_meaningful_ai_data(data):
                return data
            return None
    except:
        return None

def save_cached_ai_result(cache_key, data):
    ensure_dir(AI_CACHE_DIR)
    cache_path = os.path.join(AI_CACHE_DIR, cache_key + ".json")
    try:
        with open(cache_path, "wb") as f:
            f.write(json.dumps(data).encode("utf-8"))
    except:
        pass

def call_ai(image_path, system_prompt, normalizer=None, user_prompt=None, cache_tag=None):
    try:
        b64 = image_to_base64(image_path)
        if not user_prompt:
            user_prompt = "Analyze drawing."
        cache_key = None
        if cache_tag:
            cache_raw = u"{0}|{1}|{2}|{3}|{4}".format(
                cache_tag,
                MODEL_NAME,
                compute_file_signature(image_path),
                system_prompt,
                user_prompt
            )
            cache_key = hashlib.md5(cache_raw.encode("utf-8")).hexdigest()
            cached = load_cached_ai_result(cache_key)
            if cached is not None:
                return cached
        payload = {
            "model": MODEL_NAME,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt, "images": [b64]}],
            "format": "json", "stream": False, "options": {"temperature": 0.0}
        }
        res = requests.post(OLLAMA_URL, json=payload, timeout=300)
        res.raise_for_status()
        content = res.json()['message']['content']
        data = extract_json_object(content)
        if normalizer:
            data = normalizer(data)
        if cache_key and has_meaningful_ai_data(data):
            save_cached_ai_result(cache_key, data)
        return data
    except Exception as e:
        print("AI Interface Error: {}".format(e))
        return None

def main():
    doc = revit.doc
    active_view = doc.ActiveView
    mm_to_feet = 1.0 / 304.8
    output = script.get_output()

    # 1. SHOW INTERFACE
    fd, xaml_path = tempfile.mkstemp(suffix='.xaml')
    with os.fdopen(fd, 'wb') as f: f.write(XAML_UI.encode('utf-8'))
    window = AIProjectWindow(xaml_path)
    window.ShowDialog()
    try: os.remove(xaml_path)
    except: pass

    if not window.is_run: return

    prompt_level = u"""You are a BIM data extractor. Analyze the elevation.
1. Extract all levels with explicit markers.
2. Search for the Ground Level equation: "1FL = GL + [number]". 

*** EXTRACTION RULES ***
- If you find "1FL = GL + 300", output exactly: {"name": "GL", "offset_value": 300}.
- For other levels, extract exactly as written: {"name": "1FL+10.810", "elevation_mm": 10810}.
- REMOVE DOTS from numbers: '10.810' becomes 10810.

Format: {"levels": [...], "gl_equation": {"name": "GL", "offset_value": 300}}"""
    prompt_grid = u"""You are a BIM grid extractor for a floor plan image.

Read ONLY visible grid bubbles / grid heads / grid labels on the drawing.

RULES:
1. Extract two orthogonal directions:
   - "vertical": grid lines that run vertically on the page. Sort from left to right.
   - "horizontal": grid lines that run horizontally on the page. Sort from bottom to top.
2. Grid labels are often inside circular bubbles near the outer border of the plan. Read those bubbles first.
3. For each grid, copy the grid label EXACTLY as shown on the image.
4. Preserve letters, numbers, mixed labels, prefixes, suffixes, hyphens, dots and slashes exactly.
   Examples: A, B, 1, 2, A1, 1A, B-1, A.1, FY1, FY2, GX-3
5. If labels share a repeated text prefix, keep that full prefix on every item.
   Example: if the bubbles read FY1, FY2, FY3 then output FY1, FY2, FY3. Never shorten them to 1, 2, 3.
6. DO NOT rename labels into a sequence. DO NOT auto-complete missing labels.
7. DO NOT add parentheses, brackets or other punctuation unless they are clearly printed in the label.
8. DO NOT convert O to 0, I to 1, S to 5 unless the image clearly shows it.
9. Ignore dimensions, room names, notes, callouts, and any text that is not a real grid label.
10. If a label is unreadable, omit that grid instead of guessing.
11. distance_from_previous_mm = spacing from the previous kept grid in the same direction.
    Read the printed dimension text between adjacent grids carefully and preserve all zeros exactly.
    Example: 10000 must stay 10000. Never shorten 10000 to 1000.
 The first grid in each direction must have distance_from_previous_mm = 0.
12. Return ONLY valid JSON and nothing else.

Format:
{"vertical": [{"name": "1", "distance_from_previous_mm": 0}], "horizontal": [{"name": "A", "distance_from_previous_mm": 0}]}"""
    prompt_grid_labels = u"""You are reading only a cropped edge strip from a floor plan.

Your job is ONLY to read visible grid bubble labels in order.

RULES:
1. Read only grid labels inside circular or datum bubbles near the border of the drawing.
2. Ignore dimensions, notes, room names, legends and title block text.
3. Copy every label exactly as printed.
4. Preserve shared prefixes fully.
   Example: FY1, FY2, FY3 must stay FY1, FY2, FY3.
5. Do not invent missing labels.
6. Do not add parentheses unless they are visibly printed.
7. Return ONLY valid JSON.

Format:
{"labels": ["FY1", "FY2", "FY3"]}"""

    data_levels = None
    data_grids = None

    if window.elev_path or window.plan_path:
        output.print_md("## 🤖 AI is processing your drawings...")

    # EXECUTE AI FOR ELEVATION
    if window.elev_path:
        output.print_md("⏳ **Analyzing Elevation data...**")
        data_levels = call_ai(window.elev_path, prompt_level, cache_tag="levels")
        if data_levels: 
            output.print_md("✅ **Elevation data extracted successfully!**")
            output.print_md("### 🐛 AI Raw Data (Levels):")
            print(json.dumps(data_levels, indent=4))
        else:
            output.print_md("❌ **Failed to extract Elevation data.**")

    # EXECUTE AI FOR PLAN
    if window.plan_path:
        output.print_md("⏳ **Analyzing Floor Plan data...**")
        data_grids = call_ai(
            window.plan_path,
            prompt_grid,
            normalize_grid_payload,
            "Read the plan image and return the exact grid labels visible on the drawing. "
            "Focus on circular grid bubbles around the outer perimeter. "
            "If the labels use a repeated prefix such as FY1, FY2, FY3 then keep the full prefix on every label. "
            "Do not shorten FY1 to 1 and do not add parentheses unless they are visibly printed. "
            "For spacing values, copy the printed dimensions exactly and keep every trailing zero, for example 10000 must remain 10000.",
            cache_tag="grids"
        )
        label_crops = create_grid_label_crops(window.plan_path)
        top_labels = []
        bottom_labels = []
        left_labels = []
        right_labels = []

        if label_crops.get("top"):
            data_top = call_ai(
                label_crops["top"],
                prompt_grid_labels,
                normalize_label_payload,
                "This is the top edge of a floor plan. Read only the grid bubble labels from left to right.",
                cache_tag="grid-labels-top"
            )
            top_labels = (data_top or {}).get("labels", [])

        if label_crops.get("bottom"):
            data_bottom = call_ai(
                label_crops["bottom"],
                prompt_grid_labels,
                normalize_label_payload,
                "This is the bottom edge of a floor plan. Read only the grid bubble labels from left to right.",
                cache_tag="grid-labels-bottom"
            )
            bottom_labels = (data_bottom or {}).get("labels", [])

        if label_crops.get("left"):
            data_left = call_ai(
                label_crops["left"],
                prompt_grid_labels,
                normalize_label_payload,
                "This is the left edge of a floor plan. Read only the grid bubble labels from bottom to top.",
                cache_tag="grid-labels-left"
            )
            left_labels = (data_left or {}).get("labels", [])

        if label_crops.get("right"):
            data_right = call_ai(
                label_crops["right"],
                prompt_grid_labels,
                normalize_label_payload,
                "This is the right edge of a floor plan. Read only the grid bubble labels from bottom to top.",
                cache_tag="grid-labels-right"
            )
            right_labels = (data_right or {}).get("labels", [])

        data_grids = merge_grid_label_results(
            data_grids,
            top_labels=top_labels,
            bottom_labels=bottom_labels,
            left_labels=left_labels,
            right_labels=right_labels
        )
        if data_grids: 
            output.print_md("✅ **Floor Plan data extracted successfully!**")
            output.print_md("### 🐛 AI Raw Data (Grids):")
            print(json.dumps(data_grids, indent=4))
        else:
            output.print_md("❌ **Failed to extract Floor Plan data.**")

    output.print_md("⏳ **Rebuilding Revit Model Structure...**")
    
    # 3. REVIT EXECUTION
    with revit.Transaction("AI Full Project Rebuild"):
        
        plan_types = DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType).ToElements()
        floor_plan_type = next((t for t in plan_types if t.ViewFamily == DB.ViewFamily.FloorPlan), None)
        
        # --- PHASE A: PURGE AND INITIALIZE BASE LEVEL ---
        existing_levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        
        base_lvl = existing_levels[0]
        base_lvl.Elevation = 0.0
        try: base_lvl.Name = "1FL+0.000"
        except: base_lvl.Name = "1FL+0.000_Anchor"
        
        for i in range(1, len(existing_levels)):
            try: doc.Delete(existing_levels[i].Id)
            except: pass
            
        for g_id in DB.FilteredElementCollector(doc).OfClass(DB.Grid).ToElementIds():
            try: doc.Delete(g_id)
            except: pass

        doc.Regenerate()

        # --- PHASE B: CREATE LEVELS & FLOOR PLANS FROM AI ---
        if data_levels:
            levels_list = data_levels.get('levels', [])
            gl_data = data_levels.get('gl_equation')
            
            # Manually add GL to the list if found in equation
            if gl_data:
                offset = float(gl_data.get('offset_value', 0))
                levels_list.append({
                    "name": "GL-" + str(int(offset)), 
                    "elevation_mm": -offset
                })

            sorted_lvls = sorted(levels_list, key=lambda x: float(x.get('elevation_mm', 0)))
            
            processed_elevations = set()
            for l in sorted_lvls:
                elev_mm = float(l.get('elevation_mm', 0))
                if elev_mm in processed_elevations: continue
                processed_elevations.add(elev_mm)
                
                name_orig = str(l.get('name', 'Level')).strip()
                
                # Use the 0 level as our 1FL Anchor
                if abs(elev_mm) < 0.1: 
                    try: base_lvl.Name = name_orig
                    except: pass
                    continue
                
                # Create other levels
                elev_ft = elev_mm * mm_to_feet
                new_lvl = DB.Level.Create(doc, elev_ft)
                try: new_lvl.Name = name_orig
                except: new_lvl.Name = name_orig + " "
                
                if floor_plan_type:
                    try: DB.ViewPlan.Create(doc, floor_plan_type.Id, new_lvl.Id)
                    except: pass
            doc.Regenerate()

        # --- PHASE C: CREATE GRIDS ---
        if data_grids:
            v_data = data_grids.get('vertical', [])
            h_data = data_grids.get('horizontal', [])
            
            total_x_ft = sum(float(g.get('distance_from_previous_mm', 0)) for g in v_data) * mm_to_feet
            total_y_ft = sum(float(h.get('distance_from_previous_mm', 0)) for h in h_data) * mm_to_feet
            ext = 15.0

            # Vertical Grids
            cx = 0.0
            for g in v_data:
                cx += float(g.get('distance_from_previous_mm', 0)) * mm_to_feet
                line = DB.Line.CreateBound(DB.XYZ(cx, -ext, 0), DB.XYZ(cx, total_y_ft + ext, 0))
                grid = DB.Grid.Create(doc, line)
                try: grid.Name = str(g['name'])
                except: pass
                if isinstance(active_view, DB.ViewPlan):
                    grid.ShowBubbleInView(DB.DatumEnds.End0, active_view)
                    grid.ShowBubbleInView(DB.DatumEnds.End1, active_view)

            # Horizontal Grids
            cy = 0.0
            for g in h_data:
                cy += float(g.get('distance_from_previous_mm', 0)) * mm_to_feet
                line = DB.Line.CreateBound(DB.XYZ(-ext, cy, 0), DB.XYZ(total_x_ft + ext, cy, 0))
                grid = DB.Grid.Create(doc, line)
                try: grid.Name = str(g['name'])
                except: pass
                if isinstance(active_view, DB.ViewPlan):
                    grid.ShowBubbleInView(DB.DatumEnds.End0, active_view)
                    grid.ShowBubbleInView(DB.DatumEnds.End1, active_view)

    output.print_md("🎉 **DONE! Project Structure Synchronized.**")

if __name__ == '__main__':
    main()
