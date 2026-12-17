import sys
import json
import os

def main():
    if len(sys.argv) < 3:
        print("Missing arguments")
        return

    dwg_path = sys.argv[1]
    out_json = sys.argv[2]
    
    # Bơm thẳng thư mục vào biến môi trường PATH để thư viện tự nhận
    oda_dir = r"C:\Program Files\ODA\ODAFileConverter 27.1.0"
    if os.path.isdir(oda_dir):
        os.environ["PATH"] += os.pathsep + oda_dir
        
    try:
        import ezdxf
        from ezdxf.addons import odafc
    except Exception as e:
        with open(out_json, "w", encoding='utf-8') as f:
            json.dump({"error": "Lỗi import thư viện ezdxf: " + str(e)}, f)
        return
        
    # Cho chắc ăn, nếu thư viện cho phép gán trực tiếp:
    try:
        if hasattr(odafc, 'win_exec_path'):
            odafc.win_exec_path = os.path.join(oda_dir, "ODAFileConverter.exe")
    except:
        pass

    data_list = []
    
    try:
        doc = odafc.readfile(dwg_path)
    except Exception as e:
        with open(out_json, "w", encoding='utf-8') as f:
            json.dump({"error": "Lỗi đọc file: " + str(e)}, f)
        return

    try:
        for layout_name in doc.layouts.names():
            if layout_name.lower() == 'model':
                continue
                
            layout = doc.layouts.get(layout_name)
            viewports = layout.query('VIEWPORT')
            
            for vp in viewports:
                if vp.dxf.get('id', 0) == 1:
                    continue
                    
                vp_handle = vp.dxf.handle
                
                try:
                    w = vp.dxf.width
                    h = vp.dxf.height
                    size_str = "{:.2f} x {:.2f}".format(w, h)
                    
                    view_h = vp.dxf.view_height
                    if view_h and view_h > 0:
                        custom_scale = h / view_h
                        scale_val = 1.0 / custom_scale
                        if abs(scale_val - round(scale_val)) < 0.05:
                            scale_str = "1:{:.0f}".format(round(scale_val))
                        else:
                            scale_str = "1:{:.2f}".format(scale_val)
                    else:
                        scale_str = "N/A"
                except:
                    size_str = "N/A"
                    scale_str = "N/A"
                    
                try:
                    cx = vp.dxf.center.x
                    cy = vp.dxf.center.y
                    loc_str = "({:.2f}, {:.2f})".format(cx, cy)
                except:
                    loc_str = "N/A"
                    
                data_list.append({
                    "LayoutName": layout_name,
                    "ViewportID": vp_handle,
                    "Scale": scale_str,
                    "Location": loc_str,
                    "Size": size_str
                })
        
        with open(out_json, "w", encoding='utf-8') as f:
            json.dump({"data": data_list}, f)
            
    except Exception as e:
        with open(out_json, "w", encoding='utf-8') as f:
            json.dump({"error": "Lỗi xử lý dxf: " + str(e)}, f)

if __name__ == "__main__":
    main()
