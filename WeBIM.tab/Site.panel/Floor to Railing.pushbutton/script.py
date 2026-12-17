# -*- coding: utf-8 -*-
__title__ = 'Floor to\nRailing'
__doc__ = """Tạo Railing theo đường bao của Floor được chọn.

Cách sử dụng:
1. Chọn một hoặc nhiều Floor (Sàn).
2. Chạy công cụ này.
3. Chọn loại Railing (Lan can) từ danh sách.
4. Railing sẽ được tạo tự động theo các đường bao (kể cả lỗ mở) của Floor."""

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit import Exceptions

doc = revit.doc
uidoc = revit.uidoc
logger = script.get_logger()

class FloorSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, element):
        return isinstance(element, DB.Floor)
    def AllowReference(self, reference, position):
        return False

def main():
    # 1. Get selected floors
    selection_ids = uidoc.Selection.GetElementIds()
    floors = [doc.GetElement(x) for x in selection_ids if isinstance(doc.GetElement(x), DB.Floor)]
    
    if not floors:
        try:
            sel_refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element, 
                FloorSelectionFilter(), 
                "Chọn Floor(s) để tạo Railing"
            )
            floors = [doc.GetElement(ref.ElementId) for ref in sel_refs]
        except Exceptions.OperationCanceledException:
            script.exit()
        except Exception as e:
            logger.error("Lỗi chọn đối tượng: {}".format(e))
            script.exit()

    if not floors:
        forms.alert("Không có Floor nào được chọn.", exitscript=True)

    # 2. Select Railing Type
    railing_types = DB.FilteredElementCollector(doc).OfClass(DB.Architecture.RailingType).ToElements()
    if not railing_types:
        forms.alert("Không tìm thấy Railing Type nào trong dự án.", exitscript=True)

    class RailingTypeItem(forms.TemplateListItem):
        @property
        def name(self):
            try:
                param = self.item.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                if param and param.AsString():
                    return param.AsString()
            except:
                pass
            try:
                param2 = self.item.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
                if param2 and param2.AsString():
                    return param2.AsString()
            except:
                pass
            try:
                return DB.Element.Name.__get__(self.item)
            except:
                return "RailingType_" + str(self.item.Id.IntegerValue)

    selected_rt = forms.SelectFromList.show(
        [RailingTypeItem(rt) for rt in railing_types],
        title="Chọn loại Railing",
        button_name="Tạo Railing",
        multiselect=False
    )

    if not selected_rt:
        script.exit()

    railing_type_id = selected_rt.Id

    # 3. Create Railings
    success_count = 0
    error_count = 0

    with revit.Transaction("Tạo Railings từ Floor"):
        for floor in floors:
            level_id = floor.LevelId
            
            try:
                top_face_refs = DB.HostObjectUtils.GetTopFaces(floor)
                for ref in top_face_refs:
                    face = floor.GetGeometryObjectFromReference(ref)
                    if not face:
                        continue
                        
                    loops = face.GetEdgesAsCurveLoops()
                    for loop in loops:
                        try:
                            # Create railing
                            railing = DB.Architecture.Railing.Create(
                                doc, 
                                loop, 
                                railing_type_id, 
                                level_id
                            )
                            success_count += 1
                        except Exception as e:
                            error_count += 1
                            logger.error("Lỗi khi tạo Railing cho một đường bao: {}".format(e))
            except Exception as e:
                logger.error("Lỗi khi xử lý Floor {}: {}".format(floor.Id, e))

    # 4. Report
    if success_count > 0:
        forms.alert("Đã tạo thành công {} Railing(s).".format(success_count), title="Hoàn tất")
    if error_count > 0:
        forms.alert("Có {} lỗi xảy ra trong quá trình tạo Railing. Vui lòng kiểm tra console.".format(error_count), title="Cảnh báo")

if __name__ == '__main__':
    main()
