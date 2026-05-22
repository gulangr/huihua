import sys
import os
import sqlite3
import re 
import difflib 
import itertools                            
import subprocess                            
import json                        
import datetime                   
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QTreeView, QListWidget, QListWidgetItem,
                             QSplitter, QFileDialog, QMessageBox, QInputDialog, 
                             QToolBar, QLabel, QSpinBox, QDialog, QDialogButtonBox,
                             QScrollArea, QSlider, QPushButton, QMenu, QAbstractItemView, QTextEdit, QGroupBox,
                             QComboBox, QLineEdit, QCheckBox, QFrame)                     
from PyQt6.QtGui import QFileSystemModel, QPixmap, QIcon, QAction, QPainter, QPen, QBrush, QColor, QFont, QDrag, QPolygon, QImageReader, QPainterPath
from PyQt6.QtCore import Qt, QSettings, QSize, QDir, QEvent, QRect, pyqtSignal, QItemSelectionModel, QPoint, QRectF, QTimer

class ThumbListWidget(QListWidget):
    itemsReordered = pyqtSignal(list, int) 
    itemSwapped = pyqtSignal(str, str) 
    itemsCleared = pyqtSignal(list)                           

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setSpacing(10)
        
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False) 
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        
        self.custom_drop_idx = None 
        self.custom_swap_item = None 
        self.custom_delete_item = None                      
        self.custom_delete_pos = None                        

        self.setMouseTracking(True)
        self.cut_item_filenames = []
        self.hover_drop_idx = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for i in range(self.count()):
            item = self.item(i)
            if item.data(Qt.ItemDataRole.UserRole + 6):           
                item.setSizeHint(QSize(self.width() - 40, 40))
            elif item.data(Qt.ItemDataRole.UserRole + 7):                 
                item.setSizeHint(QSize(self.width() - 30, 80))

    def wheelEvent(self, event):
        main_app = self.window()
        speed_multiplier = float(main_app.settings.value("scroll_speed_multiplier", 0.5))
        
        from PyQt6.QtGui import QWheelEvent
        from PyQt6.QtCore import QPoint
        
        angle_delta = event.angleDelta()
        pixel_delta = event.pixelDelta()
        
        new_angle_delta = QPoint(int(angle_delta.x() * speed_multiplier), int(angle_delta.y() * speed_multiplier))
        new_pixel_delta = QPoint(int(pixel_delta.x() * speed_multiplier), int(pixel_delta.y() * speed_multiplier))
        
        new_event = QWheelEvent(
            event.position(),
            event.globalPosition(),
            new_pixel_delta,
            new_angle_delta,
            event.buttons(),
            event.modifiers(),
            event.phase(),
            event.inverted()
        )
        super().wheelEvent(new_event)

    def selectionCommand(self, index, event):
        modifiers = QApplication.keyboardModifiers()
        if modifiers & Qt.KeyboardModifier.AltModifier:
            return QItemSelectionModel.SelectionFlag.Deselect
        elif modifiers & Qt.KeyboardModifier.ControlModifier:
            return QItemSelectionModel.SelectionFlag.Select
        return super().selectionCommand(index, event)

    def keyPressEvent(self, event):
        main_app = self.window()
        
        # --- 新增：辅助打分功能 (+ 和 - 键) ---
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Minus, Qt.Key.Key_Equal):
            selected_items = self.selectedItems()
            if selected_items:
                if not hasattr(main_app, 'helper_scores_loaded'):
                    main_app.helper_scores = {}
                    if hasattr(main_app, 'db_conn'):
                        cursor = main_app.db_conn.cursor()
                        cursor.execute('''CREATE TABLE IF NOT EXISTS helper_scores 
                                          (file_path TEXT PRIMARY KEY, score INTEGER)''')
                        cursor.execute('SELECT file_path, score FROM helper_scores')
                        for row in cursor.fetchall():
                            main_app.helper_scores[row[0]] = row[1]
                    main_app.helper_scores_loaded = True
                
                # 兼容小键盘+号和主键盘=号(+)
                delta = 1 if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal) else -1
                
                for item in selected_items:
                    file_path = item.data(Qt.ItemDataRole.UserRole)
                    if file_path:
                        current_score = main_app.helper_scores.get(file_path, 0)
                        new_score = current_score + delta
                        main_app.helper_scores[file_path] = new_score
                        
                        # 写入 SQLite 数据库进行持久化
                        if hasattr(main_app, 'db_conn'):
                            cursor = main_app.db_conn.cursor()
                            cursor.execute('REPLACE INTO helper_scores (file_path, score) VALUES (?, ?)', (file_path, new_score))
                
                if hasattr(main_app, 'db_conn'):
                    main_app.db_conn.commit()
                    
                self.viewport().update()
                event.accept()
                return
        # --- 新增结束 ---

        if getattr(main_app, 'is_scoring_mode', False):
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() == Qt.Key.Key_X:
                states = getattr(main_app, 'folder_states', {}).get(main_app.current_folder, {})
                selected = [item.toolTip() for item in self.selectedItems() if states.get(item.toolTip(), 0) > 0]
                if selected:
                    self.cut_item_filenames = selected
                    self.clearSelection() 
                    self.viewport().update()
                event.accept()
                return
            elif event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() == Qt.Key.Key_V:
                if getattr(self, 'cut_item_filenames', []) and getattr(self, 'hover_drop_idx', None) is not None:
                    self.itemsReordered.emit(self.cut_item_filenames, self.hover_drop_idx)
                    self.cut_item_filenames = []
                    self.hover_drop_idx = None
                    self.viewport().update()
                event.accept()
                return
            elif event.key() == Qt.Key.Key_Escape:
                if getattr(self, 'cut_item_filenames', []):
                    self.cut_item_filenames = []
                    self.hover_drop_idx = None
                    self.viewport().update()
                    event.accept()
                    return

        if event.key() == Qt.Key.Key_Delete:
            selected_items = self.selectedItems()
            if selected_items:
                
                class DeleteConfirmBox(QMessageBox):
                    def keyPressEvent(self, e):
                        if e.key() == Qt.Key.Key_Delete:
                            self.button(QMessageBox.StandardButton.Yes).click()
                        else:
                            super().keyPressEvent(e)
                            
                msg_box = DeleteConfirmBox(self.window())
                
                msg_box.setWindowTitle("确认删除")
                msg_box.setText(f"确定要从本地硬盘永久删除选中的 {len(selected_items)} 张图片吗？\n(注: 删除后仅显示红色八叉不刷新排版，下次手动刷新时彻底消失)")
                msg_box.setIcon(QMessageBox.Icon.Warning)
                
                msg_box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                
                yes_btn = msg_box.button(QMessageBox.StandardButton.Yes)
                yes_btn.setText("是 (再按 Delete 确认)")
                
                msg_box.setDefaultButton(QMessageBox.StandardButton.Yes) 
                
                if msg_box.exec() == QMessageBox.StandardButton.Yes:
                    for item in selected_items:
                        file_name = item.toolTip()
                        
                        if file_name.startswith("🚫"): 
                            continue 
                            
                        file_path = os.path.join(main_app.current_folder, file_name)
                        
                        try:
                            if os.path.exists(file_path):
                                os.remove(file_path)
                            
                            pixmap = item.icon().pixmap(self.iconSize())
                            painter = QPainter(pixmap)
                            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                            
                            painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                            painter.setPen(Qt.PenStyle.NoPen)
                            painter.drawRect(pixmap.rect())
                            
                            pen = QPen(QColor("#F44336"), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                            painter.setPen(pen)
                            cx, cy = pixmap.width() // 2, pixmap.height() // 2
                            size = min(40, cx - 10)               
                            painter.drawLine(cx - size, cy - size, cx + size, cy + size)
                            painter.drawLine(cx + size, cy - size, cx - size, cy + size)
                            painter.end()
                            
                            item.setIcon(QIcon(pixmap))
                            item.setText(f"🚫已删除")
                            item.setToolTip(f"🚫 {file_name}")                     
                            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
                            
                        except Exception as e:
                            QMessageBox.warning(self.window(), "删除失败", f"删除文件 {file_name} 时遭遇系统拦截或占用：\n{str(e)}")
                            
                    self.clearSelection()       
                event.accept()
                return

        super().keyPressEvent(event)
        
    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        main_app = self.window()
        if getattr(main_app, 'is_scoring_mode', False) and getattr(self, 'cut_item_filenames', []):
            pos = event.position().toPoint()
            closest_idx = self.count()
            min_dist = float('inf')
            states = getattr(main_app, 'folder_states', {}).get(main_app.current_folder, {})
            
            has_green = False
            for i in range(self.count()):
                item = self.item(i)
                if states.get(item.toolTip(), 0) > 0:
                    has_green = True
                    rect = self.visualItemRect(item)
                    dist = (rect.center().x() - pos.x())**2 + (rect.center().y() - pos.y())**2
                    if dist < min_dist:
                        min_dist = dist
                        if pos.x() > rect.center().x(): closest_idx = i + 1
                        else: closest_idx = i
            
            if has_green:
                self.hover_drop_idx = closest_idx
            else:
                self.hover_drop_idx = 0               
            self.viewport().update()
        else:
            if getattr(self, 'hover_drop_idx', None) is not None:
                self.hover_drop_idx = None
                self.viewport().update()

    def leaveEvent(self, event):
        if getattr(self, 'hover_drop_idx', None) is not None:
            self.hover_drop_idx = None
            self.viewport().update()
        super().leaveEvent(event)

    def startDrag(self, supportedActions):
        drag = QDrag(self)
        mimeData = self.model().mimeData(self.selectedIndexes())
        drag.setMimeData(mimeData)
        drag.setPixmap(QPixmap(0, 0))                      
        drag.exec(supportedActions, Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        main_app = self.window()
        is_freq_mode = hasattr(main_app, 'freq_search_btn') and main_app.freq_search_btn.isChecked()
        is_single_lora = hasattr(main_app, 'single_lora_btn') and main_app.single_lora_btn.isChecked()
        if getattr(main_app, 'is_scoring_mode', False) or getattr(main_app, 'is_contrast_group_mode', False) or is_freq_mode or is_single_lora:
            event.accept()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        main_app = self.window()
        is_freq_mode = hasattr(main_app, 'freq_search_btn') and main_app.freq_search_btn.isChecked()
        is_single_lora = hasattr(main_app, 'single_lora_btn') and main_app.single_lora_btn.isChecked()
        is_contrast_mode = getattr(main_app, 'is_contrast_group_mode', False)
        is_scoring_mode = getattr(main_app, 'is_scoring_mode', False)

        if not is_scoring_mode and not is_contrast_mode and not is_freq_mode and not is_single_lora:
            super().dragMoveEvent(event)
            return

        pos = event.position().toPoint()
        target_item = self.itemAt(pos)
        selected_items = self.selectedItems()
        source_item = selected_items[0] if selected_items else None

        # 【核心修改】：通过遍历判断起点和终点之间是否跨越了组别(标题或分割线)
        allow_interaction = True
        if (is_freq_mode or is_single_lora) and source_item:
            src_row = self.row(source_item)
            if target_item:
                tgt_row = self.row(target_item)
                for r in range(min(src_row, tgt_row), max(src_row, tgt_row) + 1):
                    if not (self.item(r).flags() & Qt.ItemFlag.ItemIsSelectable):
                        allow_interaction = False
                        break

        if not allow_interaction:
            event.ignore()
            self.custom_drop_idx = None
            self.custom_swap_item = None
            self.viewport().update()
            return

        event.accept()
        
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.custom_delete_item = None
        self.custom_delete_pos = None
        is_swap_mode = False
        is_delete_mode = False
        
        states = getattr(main_app, 'folder_states', {}).get(main_app.current_folder, {})
        target_file = target_item.toolTip() if target_item else None
        target_state = states.get(target_file, 0) if target_file else 0

        in_green_area = False
        if is_contrast_mode or is_freq_mode or is_single_lora:
            in_green_area = True
        elif target_state > 0:
            in_green_area = True 
        elif target_item is None:
            green_area_rect = QRect()
            for i in range(self.count()):
                item = self.item(i)
                if states.get(item.toolTip(), 0) > 0:
                    rect = self.visualItemRect(item)
                    if green_area_rect.isNull(): green_area_rect = rect
                    else: green_area_rect = green_area_rect.united(rect)
            if not green_area_rect.isNull() and green_area_rect.contains(pos):
                in_green_area = True

        if not in_green_area:
            is_delete_mode = True
            self.custom_delete_item = target_item
            self.custom_delete_pos = pos

        if not is_delete_mode:
            if allow_interaction and len(selected_items) == 1 and target_item and target_item != source_item:
                dragged_file = source_item.toolTip()
                if is_contrast_mode or is_freq_mode or is_single_lora or (states.get(dragged_file, 0) > 0 and target_state > 0):
                    rect = self.visualItemRect(target_item)
                    width = rect.width()
                    center_zone_left = rect.left() + width * 0.25
                    center_zone_right = rect.right() - width * 0.25
                    if center_zone_left < pos.x() < center_zone_right:
                        is_swap_mode = True
                        self.custom_swap_item = target_item

            if not is_swap_mode and allow_interaction:
                if target_item:
                    rect = self.visualItemRect(target_item)
                    if pos.x() > rect.center().x():
                        self.custom_drop_idx = self.row(target_item) + 1
                    else:
                        self.custom_drop_idx = self.row(target_item)
                else:
                    closest_idx = self.count()
                    min_dist = float('inf')
                    for i in range(self.count()):
                        item = self.item(i)
                        
                        # 空隙插入时的同组判断
                        if (is_freq_mode or is_single_lora) and source_item:
                            is_same_group = True
                            src_row = self.row(source_item)
                            for r in range(min(src_row, i), max(src_row, i) + 1):
                                if not (self.item(r).flags() & Qt.ItemFlag.ItemIsSelectable):
                                    is_same_group = False
                                    break
                            if not is_same_group or not (item.flags() & Qt.ItemFlag.ItemIsSelectable):
                                continue

                        if is_contrast_mode or is_freq_mode or is_single_lora or states.get(item.toolTip(), 0) > 0:
                            rect = self.visualItemRect(item)
                            dist = (rect.center().x() - pos.x())**2 + (rect.center().y() - pos.y())**2
                            if dist < min_dist:
                                min_dist = dist
                                if pos.x() > rect.center().x(): closest_idx = i + 1
                                else: closest_idx = i
                    self.custom_drop_idx = closest_idx

        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.custom_delete_item = None
        self.custom_delete_pos = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        main_app = self.window()
        is_freq_mode = hasattr(main_app, 'freq_search_btn') and main_app.freq_search_btn.isChecked()
        is_single_lora = hasattr(main_app, 'single_lora_btn') and main_app.single_lora_btn.isChecked()
        is_contrast_mode = getattr(main_app, 'is_contrast_group_mode', False)
        is_scoring_mode = getattr(main_app, 'is_scoring_mode', False)

        if not is_scoring_mode and not is_contrast_mode and not is_freq_mode and not is_single_lora:
            event.ignore()
            return

        if event.source() == self and getattr(self, 'custom_delete_pos', None) is not None:
            self.custom_delete_pos = None
            self.custom_delete_item = None
            self.viewport().update()
            selected_filenames = [item.toolTip() for item in self.selectedItems()]
            if selected_filenames:
                event.ignore()
                self.itemsCleared.emit(selected_filenames) 
            else:
                event.ignore()
            return

        if event.source() == self and getattr(self, 'custom_swap_item', None) is not None:
            source_item = self.selectedItems()[0]
            target_item = self.custom_swap_item
            source_file = source_item.toolTip()
            target_file = target_item.toolTip()
            
            self.custom_drop_idx = None
            self.custom_swap_item = None
            self.viewport().update()
            event.ignore()
            
            # 【单LORA及同频检索 专属：直接操作UI内存元素，不通过数据库后端】
            if is_single_lora or is_freq_mode:
                idx1 = self.row(source_item)
                idx2 = self.row(target_item)
                if idx1 > idx2: idx1, idx2 = idx2, idx1
                it2 = self.takeItem(idx2)
                it1 = self.takeItem(idx1)
                self.insertItem(idx1, it2)
                self.insertItem(idx2, it1)
                it1.setSelected(True)
                
                if is_freq_mode and hasattr(main_app, 'save_freq_order_from_ui'):
                    main_app.save_freq_order_from_ui()
            else:
                self.itemSwapped.emit(source_file, target_file)
            return

        if event.source() == self and getattr(self, 'custom_drop_idx', None) is not None:
            drop_idx = self.custom_drop_idx
            self.custom_drop_idx = None
            self.viewport().update()
            selected_items = self.selectedItems()
            selected_filenames = [item.toolTip() for item in selected_items]
            if not selected_filenames:
                event.ignore()
                return
            event.ignore() 
            
            # 【单LORA及同频检索 专属：直接操作UI内存元素，不通过数据库后端】
            if is_single_lora or is_freq_mode:
                source_item = selected_items[0]
                src_idx = self.row(source_item)
                if drop_idx > src_idx:
                    drop_idx -= 1
                if drop_idx != src_idx:
                    it = self.takeItem(src_idx)
                    self.insertItem(drop_idx, it)
                    it.setSelected(True)
                    
                    if is_freq_mode and hasattr(main_app, 'save_freq_order_from_ui'):
                        main_app.save_freq_order_from_ui()
            else:
                self.itemsReordered.emit(selected_filenames, drop_idx)
        else:
            self.custom_drop_idx = None
            self.custom_swap_item = None
            self.custom_delete_item = None
            self.custom_delete_pos = None
            self.viewport().update()
            
            if is_scoring_mode or is_contrast_mode or is_freq_mode or is_single_lora:
                event.ignore()
            else:
                super().dropEvent(event)

    

    def paintEvent(self, event):
        super().paintEvent(event)
        
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        main_app = self.window()
        ref_file = getattr(main_app, 'reference_file', None)
        if ref_file:
            for i in range(self.count()):
                item = self.item(i)
                if item and item.toolTip() == ref_file:
                    rect = self.visualItemRect(item)
                    spacing = self.spacing()
                    line_x = rect.right() + spacing // 2
                    
                    pen_ref = QPen(QColor("#000000"), 4, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen_ref)
                    painter.drawLine(int(line_x), int(rect.top() - 5), int(line_x), int(rect.bottom() + 5))
                    break

        main_app = self.window()
        lora_groups = getattr(main_app, 'current_lora_groups', [])
        if lora_groups:
            pen_blue = QPen(QColor("#03A9F4"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen_blue)
            painter.setBrush(QBrush(QColor(3, 169, 244, 20))) 
            
            for group in lora_groups:
                rects = []
                for i in range(self.count()):
                    item = self.item(i)
                    if item and item.toolTip() in group:
                        rects.append(self.visualItemRect(item))
                
                if not rects:
                    continue
                    
                merged_path = QPainterPath()
                
                for r in rects:
                    temp = QPainterPath()
                    temp.addRect(QRectF(r.adjusted(-4, -4, 4, 4)))
                    merged_path = merged_path.united(temp)
                    
                for r1 in rects:
                    has_right = False
                    has_bottom = False
                    r_right = None
                    r_bottom = None
                    
                    for r2 in rects:
                        if r1 == r2: continue
                        
                        if min(r1.bottom(), r2.bottom()) - max(r1.top(), r2.top()) > r1.height() * 0.3:
                            gap_x = r2.left() - r1.right()
                            if 0 < gap_x < 150:                         
                                has_right = True
                                if not r_right or r2.left() < r_right.left():          
                                    r_right = r2
                                    
                        if min(r1.right(), r2.right()) - max(r1.left(), r2.left()) > r1.width() * 0.3:
                            gap_y = r2.top() - r1.bottom()
                            if 0 < gap_y < 150:
                                has_bottom = True
                                if not r_bottom or r2.top() < r_bottom.top():          
                                    r_bottom = r2
                    
                    if has_right:
                        b_top = min(r1.top(), r_right.top()) - 4
                        b_bottom = max(r1.bottom(), r_right.bottom()) + 4
                        b_left = r1.right() - 4
                        b_right = r_right.left() + 4
                        temp = QPainterPath()
                        temp.addRect(QRectF(b_left, b_top, b_right - b_left, b_bottom - b_top))
                        merged_path = merged_path.united(temp)
                        
                    if has_bottom:
                        b_left = min(r1.left(), r_bottom.left()) - 4
                        b_right = max(r1.right(), r_bottom.right()) + 4
                        b_top = r1.bottom() - 4
                        b_bottom = r_bottom.top() + 4
                        temp = QPainterPath()
                        temp.addRect(QRectF(b_left, b_top, b_right - b_left, b_bottom - b_top))
                        merged_path = merged_path.united(temp)
                        
                    if has_right and has_bottom:
                        b_left = r1.right() - 4
                        b_right = r_right.left() + 4
                        b_top = r1.bottom() - 4
                        b_bottom = r_bottom.top() + 4
                        temp = QPainterPath()
                        temp.addRect(QRectF(b_left, b_top, b_right - b_left, b_bottom - b_top))
                        merged_path = merged_path.united(temp)
                        
                simplified_path = merged_path.simplified()
                
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(3, 169, 244, 20)))
                painter.drawPath(simplified_path)
                
                hidden_vertical_ranges = []
                for i in range(len(rects) - 1):
                    r1 = rects[i]
                    r2 = rects[i+1]
                    
                    if r2.top() > r1.bottom() - r1.height() * 0.5:
                        x1 = r1.right() + 4
                        hidden_vertical_ranges.append((x1, r1.top() - 6, r1.bottom() + 6))
                        
                        x2 = r2.left() - 4
                        hidden_vertical_ranges.append((x2, r2.top() - 6, r2.bottom() + 6))
                        
                painter.setPen(pen_blue)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                
                if not hidden_vertical_ranges:
                    painter.strokePath(simplified_path, pen_blue)
                else:
                    final_path = QPainterPath()
                    polygons = simplified_path.toSubpathPolygons()
                    
                    for poly in polygons:
                        n = poly.size()
                        if n == 0: continue
                        
                        hidden_flags = [False] * n
                        for i in range(n):
                            p1 = poly.at(i)
                            p2 = poly.at((i + 1) % n)
                            
                            if abs(p1.x() - p2.x()) < 1.0:
                                x = p1.x()
                                min_y = min(p1.y(), p2.y())
                                max_y = max(p1.y(), p2.y())
                                
                                for hx, h_min_y, h_max_y in hidden_vertical_ranges:
                                    if abs(x - hx) < 2.0 and min_y >= h_min_y and max_y <= h_max_y:
                                        hidden_flags[i] = True
                                        break
                                        
                        if not any(hidden_flags):
                            final_path.addPolygon(poly)
                            continue
                            
                        start_idx = 0
                        for i in range(n):
                            if hidden_flags[i] and not hidden_flags[(i + 1) % n]:
                                start_idx = (i + 1) % n
                                break
                                
                        is_drawing = False
                        for step in range(n):
                            idx = (start_idx + step) % n
                            if hidden_flags[idx]:
                                is_drawing = False             
                            else:
                                p1 = poly.at(idx)
                                p2 = poly.at((idx + 1) % n)
                                if not is_drawing:
                                    final_path.moveTo(p1)        
                                    is_drawing = True
                                final_path.lineTo(p2)          
                                
                    painter.strokePath(final_path, pen_blue)
        
        if getattr(self, 'custom_delete_pos', None) is not None:
            if getattr(self, 'custom_delete_item', None):
                rect = self.visualItemRect(self.custom_delete_item)
                cx, cy = rect.center().x(), rect.center().y()
            else:
                cx, cy = self.custom_delete_pos.x(), self.custom_delete_pos.y()
                
            pen_cross = QPen(QColor("#F44336"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen_cross)
            size = 20
            painter.drawLine(cx - size, cy - size, cx + size, cy + size)
            painter.drawLine(cx - size, cy + size, cx + size, cy - size)
            
            painter.end()
            return            

        if getattr(self, 'custom_swap_item', None) is not None:
            rect = self.visualItemRect(self.custom_swap_item)
            
            pen_dash = QPen(QColor("#4CAF50"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen_dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            
            cx, cy = rect.center().x(), rect.center().y()
            painter.setBrush(QBrush(QColor("#4CAF50")))
            painter.setPen(Qt.PenStyle.NoPen)
            
            painter.drawRect(cx - 15, cy - 10, 20, 4)
            poly_right = QPolygon([QPoint(cx + 5, cy - 15), QPoint(cx + 5, cy - 5), QPoint(cx + 15, cy - 10)])
            painter.drawPolygon(poly_right)
            
            painter.drawRect(cx - 5, cy + 6, 20, 4)
            poly_left = QPolygon([QPoint(cx - 5, cy + 1), QPoint(cx - 5, cy + 11), QPoint(cx - 15, cy + 6)])
            painter.drawPolygon(poly_left)
            
            painter.end()
            return 
            
        active_drop_idx = getattr(self, 'custom_drop_idx', None)
        if active_drop_idx is None:
            active_drop_idx = getattr(self, 'hover_drop_idx', None)
            
        if active_drop_idx is not None:
            idx = active_drop_idx
            item_left = self.item(idx - 1) if idx > 0 else None
            item_right = self.item(idx) if idx < self.count() else None
            
            rect_left = self.visualItemRect(item_left) if item_left else None
            rect_right = self.visualItemRect(item_right) if item_right else None
            
            pen_dash = QPen(QColor("#4CAF50"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen_dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            
            if rect_left: painter.drawRect(rect_left)
            if rect_right: painter.drawRect(rect_right)
                
            spacing = self.spacing()
            if rect_left and rect_right:
                if abs(rect_left.y() - rect_right.y()) < 10:
                    line_x = (rect_left.right() + rect_right.left()) // 2
                    line_y1, line_y2 = min(rect_left.top(), rect_right.top()), max(rect_left.bottom(), rect_right.bottom())
                else:
                    line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            elif rect_left:
                line_x, line_y1, line_y2 = rect_left.right() + spacing // 2, rect_left.top(), rect_left.bottom()
            elif rect_right:
                line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            else:
                painter.end()
                return
                
            pen_line = QPen(QColor("black"), 2, Qt.PenStyle.SolidLine)
            painter.setPen(pen_line)
            painter.drawLine(line_x, line_y1, line_x, line_y2)
            
            painter.setBrush(QBrush(QColor("black")))
            painter.setPen(Qt.PenStyle.NoPen)
            mid_y = (line_y1 + line_y2) // 2
            
            poly_left = QPolygon([QPoint(line_x - 12, mid_y - 6), QPoint(line_x - 12, mid_y + 6), QPoint(line_x - 2, mid_y)])
            painter.drawPolygon(poly_left)
            
            poly_right = QPolygon([QPoint(line_x + 12, mid_y - 6), QPoint(line_x + 12, mid_y + 6), QPoint(line_x + 2, mid_y)])
            painter.drawPolygon(poly_right)
            
        cut_files = getattr(self, 'cut_item_filenames', [])
        if cut_files:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 150)))          
            for i in range(self.count()):
                item = self.item(i)
                if item and item.toolTip() in cut_files:
                    rect = self.visualItemRect(item)
                    painter.drawRoundedRect(rect, 4, 4)
                    
                    painter.setPen(QColor("#FFFFFF"))
                    font = QFont("Arial", 12, QFont.Weight.Bold)
                    painter.setFont(font)
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "✂️ 剪切中")

        main_app = self.window()
        best_images_dict = getattr(main_app, 'best_lora_images', {}).get(getattr(main_app, 'current_folder', ''), {})
        best_files = set(best_images_dict.values()) if best_images_dict else set()
        
        if best_files:
            for i in range(self.count()):
                item = self.item(i)
                if not item: continue
                file_name = item.toolTip()
                if not file_name: continue
                
                if file_name in best_files:
                    rect = self.visualItemRect(item)
                    cx, cy = rect.center().x(), rect.center().y()
                    
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor("#4CAF50")))     
                    circle_rect = QRectF(cx - 15, cy - 15, 30, 30)
                    painter.drawEllipse(circle_rect)
                    
                    painter.setPen(QPen(QColor("#FFFFFF")))
                    font = QFont("Microsoft YaHei", 14, QFont.Weight.Bold)
                    painter.setFont(font)
                    painter.drawText(circle_rect, Qt.AlignmentFlag.AlignCenter, "优")

        main_app = self.window()
        if hasattr(main_app, 'floating_compare_win') and main_app.floating_compare_win and main_app.floating_compare_win.isVisible():
            if hasattr(main_app.floating_compare_win, 'hint_btn') and main_app.floating_compare_win.hint_btn.isChecked():
                floated_files = set()
                for i in range(main_app.floating_compare_win.rows_layout.count()):
                    w = main_app.floating_compare_win.rows_layout.itemAt(i).widget()
                    if w and hasattr(w, 'list_widget'):
                        flw = w.list_widget
                        for j in range(flw.count()):
                            f_item = flw.item(j)
                            if f_item and f_item.toolTip():
                                floated_files.add(f_item.toolTip())
                
                states = getattr(main_app, 'folder_states', {}).get(main_app.current_folder, {})
                
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor("#FF9800")))       
                
                for i in range(self.count()):
                    item = self.item(i)
                    if not item: continue
                    file_name = item.toolTip()
                    if not file_name: continue
                    
                    if file_name not in floated_files and states.get(file_name, 0) <= 0:
                        rect = self.visualItemRect(item)
                        triangle_size = 20
                        poly = QPolygon([
                            QPoint(rect.right(), rect.top()),
                            QPoint(rect.right() - triangle_size, rect.top()),
                            QPoint(rect.right(), rect.top() + triangle_size)
                        ])
                        painter.drawPolygon(poly)

        # --- 新增：辅助打分显示 ---
        # 如果尚未从数据库加载评分，则先加载
        if not hasattr(main_app, 'helper_scores_loaded'):
            main_app.helper_scores = {}
            if hasattr(main_app, 'db_conn'):
                cursor = main_app.db_conn.cursor()
                cursor.execute('''CREATE TABLE IF NOT EXISTS helper_scores 
                                  (file_path TEXT PRIMARY KEY, score INTEGER)''')
                cursor.execute('SELECT file_path, score FROM helper_scores')
                for row in cursor.fetchall():
                    main_app.helper_scores[row[0]] = row[1]
            main_app.helper_scores_loaded = True
            
        helper_scores = getattr(main_app, 'helper_scores', {})
        if helper_scores:
            for i in range(self.count()):
                item = self.item(i)
                if not item: continue
                file_path = item.data(Qt.ItemDataRole.UserRole)
                if not file_path: continue
                
                score = helper_scores.get(file_path, 0)
                if score != 0:
                    rect = self.visualItemRect(item)
                    painter.setPen(Qt.PenStyle.NoPen)
                    
                    score_text = f"+{score}" if score > 0 else str(score)
                    display_text = f"❤️ {score_text}"
                    
                    # 字体大小减小到原先的约 80% (12 -> 9)
                    font = QFont("Microsoft YaHei", 9, QFont.Weight.Bold)
                    painter.setFont(font)
                    fm = painter.fontMetrics()
                    
                    t_rect = fm.boundingRect(display_text)
                    # 居中显示，并整体向上位移约 25-30px，以防遮挡缩略图底部的 NO.xxxx 标签
                    t_rect.moveTo(int(rect.center().x() - t_rect.width() / 2), int(rect.bottom() - t_rect.height() - 30))
                    
                    # 绘制背景半透明黑底，缩小 padding 让黑框显得更精致
                    bg_rect = QRectF(t_rect).adjusted(-4, -1, 4, 1)
                    painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                    painter.drawRoundedRect(bg_rect, 4, 4)
                    
                    # 绘制文字
                    painter.setPen(QColor("#FFFFFF"))
                    painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, display_text)
        # --- 新增结束 ---

        # --- 新增：计算器粉色标显示 ---
        is_calc_on = hasattr(main_app, 'calc_match_btn') and main_app.calc_match_btn.isChecked() and main_app.calc_match_btn.isEnabled()
        pink_matches = getattr(main_app, 'pink_mark_matches', {})
        if is_calc_on and pink_matches:
            for i in range(self.count()):
                item = self.item(i)
                if not item: continue
                file_name = item.toolTip()
                matches = pink_matches.get(file_name)
                if matches:
                    rect = self.visualItemRect(item)
                    badge_w = 40
                    badge_h = 20
                    start_x = rect.right() - badge_w - 5
                    start_y = rect.top() + 5
                    
                    painter.setPen(Qt.PenStyle.NoPen)
                    for b_idx, g_no in enumerate(matches):
                        y_pos = start_y + b_idx * (badge_h + 2)
                        b_rect = QRectF(start_x, y_pos, badge_w, badge_h)
                        
                        painter.setBrush(QBrush(QColor("#E91E63")))
                        painter.drawRoundedRect(b_rect, 4, 4)
                        
                        painter.setPen(QColor("#FFFFFF"))
                        font = QFont("Arial", 9, QFont.Weight.Bold)
                        painter.setFont(font)
                        painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, f"{g_no:04d}")
                        painter.setPen(Qt.PenStyle.NoPen)
        # --- 新增结束 ---

        painter.end()

class SettingsDialog(QDialog):
    def __init__(self, current_percent, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置缩略图比例")
        self.setFixedSize(250, 100)
        
        layout = QVBoxLayout()
        
        h_layout = QHBoxLayout()
        h_layout.addWidget(QLabel("缩略图占原图比例 (%):"))
        self.spin_box = QSpinBox()
        self.spin_box.setRange(1, 100)
        self.spin_box.setValue(current_percent)
        h_layout.addWidget(self.spin_box)
        layout.addLayout(h_layout)
        
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        
        self.setLayout(layout)

    def get_percent(self):
        return self.spin_box.value()

class LoraSearchDialog(QDialog):
    def __init__(self, lora_names, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("检索 LORA (符合条件的图片将以紫框高亮)")
        self.resize(420, 420)               
        self.original_height = 420         
        
        self.setModal(False) 
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        layout = QVBoxLayout(self)
        
        h_header = QHBoxLayout()
        h_header.addWidget(QLabel("Lora 名称 (留空不计算，X为任意)"))
        h_header.addWidget(QLabel("权重 (X为任意)"))
        layout.addLayout(h_header)
        
        self.rows = []
        self.row_widgets = []                    
        for i in range(6):
            row_w = QWidget()
            h_layout = QHBoxLayout(row_w)
            h_layout.setContentsMargins(0, 0, 0, 0)
            
            combo = QComboBox()
            combo.addItem("") 
            combo.addItem("X") 
            combo.addItems(sorted(list(lora_names)))
            combo.setMinimumWidth(220)
            
            line_edit = QLineEdit("0.8")
            line_edit.setMinimumWidth(80)
            
            h_layout.addWidget(combo)
            h_layout.addWidget(line_edit)
            
            self.rows.append((combo, line_edit))
            self.row_widgets.append(row_w)
            layout.addWidget(row_w)
            
        self.nav_widget = QWidget()
        nav_layout = QHBoxLayout(self.nav_widget)
        nav_layout.setContentsMargins(0, 10, 0, 10)
        
        self.result_label = QLabel("当前未计算")
        self.result_label.setStyleSheet("color: #9C27B0; font-weight: bold; font-size: 13px;")
        nav_layout.addWidget(self.result_label)
        
        nav_layout.addStretch()
        
        self.prev_btn = QPushButton("上一个")
        self.prev_btn.setEnabled(False)
        self.prev_btn.clicked.connect(self.on_prev_match)
        nav_layout.addWidget(self.prev_btn)
        
        self.next_btn = QPushButton("下一个")
        self.next_btn.setEnabled(False)
        self.next_btn.clicked.connect(self.on_next_match)
        nav_layout.addWidget(self.next_btn)
        
        layout.addWidget(self.nav_widget)
        
        self.matched_list = []
        self.current_match_idx = -1

        btn_layout = QHBoxLayout()
        
        self.shrink_btn = QPushButton("缩小挂载")
        self.shrink_btn.setCheckable(True)
        self.shrink_btn.setStyleSheet("""
            QPushButton:checked { background-color: #FF9800; color: white; font-weight: bold; border-radius: 4px; padding: 8px; font-size: 14px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 8px; font-size: 14px; }
        """)
        self.shrink_btn.clicked.connect(self.on_shrink_toggled)
        btn_layout.addWidget(self.shrink_btn)
        
        self.incremental_btn = QPushButton("增量模式")
        self.incremental_btn.setCheckable(True)
        self.incremental_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; color: white; font-weight: bold; border-radius: 4px; padding: 8px; font-size: 14px;
            }
            QPushButton {
                background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 8px; font-size: 14px;
            }
        """)
        btn_layout.addWidget(self.incremental_btn)
        
        self.calc_btn = QPushButton("计算并在图库中标记")
        self.calc_btn.setStyleSheet("""
            QPushButton { background-color: #9C27B0; color: white; font-weight: bold; border-radius: 4px; padding: 8px; font-size: 14px; }
            QPushButton:hover { background-color: #BA68C8; }
        """)
        self.calc_btn.clicked.connect(self.on_compute)
        btn_layout.addWidget(self.calc_btn)
        
        layout.addLayout(btn_layout)

    def on_shrink_toggled(self, checked):
        if not hasattr(self, 'base_title'):
            self.base_title = self.windowTitle().replace("🔽 ", "").replace("🔼 ", "")

        if checked:
            self.shrink_btn.setText("🔽 恢复大小")
            self.setWindowTitle("🔽 " + self.base_title + " (已挂载)")
            for w in self.row_widgets: w.hide()
            self.setMinimumHeight(0)
            self.resize(self.width(), self.original_height // 3)
        else:
            self.shrink_btn.setText("缩小挂载")
            self.setWindowTitle(self.base_title)
            for w in self.row_widgets: w.show()
            self.resize(self.width(), self.original_height)

    def closeEvent(self, event):
        if hasattr(self.main_app, 'matched_lora_files'):
            self.main_app.matched_lora_files.clear()
            self.main_app.load_images(self.main_app.current_folder)
        super().closeEvent(event)
        
    def on_compute(self):
        conditions = []
        for combo, le in self.rows:
            name = combo.currentText().strip()
            if name != "": 
                weight = le.text().strip()
                if not weight:
                    weight = "X"
                conditions.append((name, weight))
        
        is_incremental = self.incremental_btn.isChecked()
        self.main_app.apply_lora_search(conditions, is_incremental)
        
        self.matched_list = []
        list_w = self.main_app.list_widget
        for i in range(list_w.count()):
            item = list_w.item(i)
            if item.toolTip() in self.main_app.matched_lora_files:
                self.matched_list.append(item.toolTip())
                
        count = len(self.matched_list)
        if count > 0:
            self.prev_btn.setEnabled(True)
            self.next_btn.setEnabled(True)
            self.current_match_idx = 0
            self.highlight_current_match()
        else:
            self.result_label.setText("未命中任何图片")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            self.current_match_idx = -1

    def highlight_current_match(self):
        if 0 <= self.current_match_idx < len(self.matched_list):
            target_file = self.matched_list[self.current_match_idx]
            self.result_label.setText(f"命中 {len(self.matched_list)} 个 (当前第 {self.current_match_idx + 1} 个)")
            
            list_w = self.main_app.list_widget
            
            list_w.clearSelection()
            
            for i in range(list_w.count()):
                item = list_w.item(i)
                if item.toolTip() == target_file:
                    list_w.setCurrentItem(item)
                    item.setSelected(True)                        
                    list_w.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
                    break

    def on_prev_match(self):
        if self.matched_list:
            self.current_match_idx = (self.current_match_idx - 1) % len(self.matched_list)
            self.highlight_current_match()

    def on_next_match(self):
        if self.matched_list:
            self.current_match_idx = (self.current_match_idx + 1) % len(self.matched_list)
            self.highlight_current_match()

class ClickableLoraLabel(QLabel):
    doubleClicked = pyqtSignal(str)
    
    def __init__(self, lora_name, text, parent=None):
        super().__init__(text, parent)
        self.lora_name = lora_name
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setStyleSheet("font-family: Consolas, 'Microsoft YaHei'; font-size: 13px; line-height: 1.5; background-color: transparent;")
        self.setWordWrap(True)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.lora_name)
        super().mouseDoubleClickEvent(event)

class VarCheckBoxLabel(QLabel):
    toggled = pyqtSignal(str, bool)
    
    def __init__(self, lora_name, is_active=False, parent=None):
        super().__init__(parent)
        self.lora_name = lora_name
        self.is_active = is_active
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("双击设为检索变量")
        self.update_ui()

    def update_ui(self):
        if self.is_active:
            self.setText(" 🔄 变量 ")
            self.setStyleSheet("font-size: 13px; color: #9C27B0; font-weight: bold; border: 2px solid #9C27B0; border-radius: 4px; background-color: rgba(156, 39, 176, 0.1); padding: 4px;")
        else:
            self.setText(" ⬜ 固定 ")
            self.setStyleSheet("font-size: 13px; color: #9E9E9E; font-weight: bold; border: 2px solid #9E9E9E; border-radius: 4px; padding: 4px;")

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.is_active = not self.is_active
            self.update_ui()
            self.toggled.emit(self.lora_name, self.is_active)
        super().mouseDoubleClickEvent(event)


class GroupSelectDialog(QDialog):
    def __init__(self, groups, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setFixedSize(300, 100)
        layout = QVBoxLayout(self)
        self.combo = QComboBox()
        self.combo.addItems(groups)
        layout.addWidget(self.combo)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def get_selected_group(self):
        return self.combo.currentText()

class GroupManagerDialog(QDialog):
    groupSelected = pyqtSignal(str)

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("对比组管理")
        self.setFixedSize(350, 400)
        layout = QVBoxLayout(self)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self.on_double_click)
        layout.addWidget(self.list_widget)

        btn_layout = QHBoxLayout()
        self.new_btn = QPushButton("新增")
        self.new_btn.clicked.connect(self.on_new)
        btn_layout.addWidget(self.new_btn)
        
        self.rename_btn = QPushButton("重命名")
        self.rename_btn.clicked.connect(self.on_rename)
        self.delete_btn = QPushButton("删除")
        self.delete_btn.clicked.connect(self.on_delete)
        btn_layout.addWidget(self.rename_btn)
        btn_layout.addWidget(self.delete_btn)
        layout.addLayout(btn_layout)

        self.refresh_list()

    def refresh_list(self):
        self.list_widget.clear()
        folder = self.main_app.current_folder
        groups = self.main_app.contrast_groups.get(folder, {})
        self.list_widget.addItems(sorted(groups.keys()))

    def on_double_click(self, item):
        self.groupSelected.emit(item.text())
        self.accept()

    def on_new(self):
        folder = self.main_app.current_folder
        if not folder: return
        groups = self.main_app.contrast_groups.setdefault(folder, {})
        idx = 1
        new_name = f"新建对比组{idx:02d}"
        while new_name in groups:
            idx += 1
            new_name = f"新建对比组{idx:02d}"
            
        final_name, ok = QInputDialog.getText(self, "新增对比组", "请输入新对比组名称:", text=new_name)
        if ok and final_name and final_name.strip():
            if final_name in groups:
                QMessageBox.warning(self, "错误", "对比组名称已存在！")
                return
            groups[final_name] = {}
            self.main_app.save_contrast_group_to_db(folder, final_name)
            self.refresh_list()

    def on_rename(self):
        item = self.list_widget.currentItem()
        if not item: return
        old_name = item.text()
        
        if old_name == "默认对比组":
            QMessageBox.warning(self, "提示", "【默认对比组】为系统保留，无法重命名！")
            return
            
        new_name, ok = QInputDialog.getText(self, "重命名对比组", "新名称:", text=old_name)
        if ok and new_name and new_name.strip() and new_name != old_name:
            folder = self.main_app.current_folder
            groups = self.main_app.contrast_groups.setdefault(folder, {})
            if new_name in groups:
                QMessageBox.warning(self, "错误", "对比组名称已存在！")
                return
            groups[new_name] = groups.pop(old_name)
            self.main_app.rename_contrast_group_in_db(folder, old_name, new_name)
            if getattr(self.main_app, 'current_contrast_group', None) == old_name:
                self.main_app.current_contrast_group = new_name
            self.refresh_list()

    def on_delete(self):
        item = self.list_widget.currentItem()
        if not item: return
        group_name = item.text()
        
        if group_name == "默认对比组":
            QMessageBox.warning(self, "提示", "【默认对比组】为系统保留，无法删除！")
            return
            
        reply = QMessageBox.question(self, "确认删除", f"确定要删除对比组 '{group_name}' 吗？\n(仅删除分组，不删除物理文件)")
        if reply == QMessageBox.StandardButton.Yes:
            folder = self.main_app.current_folder
            groups = self.main_app.contrast_groups.get(folder, {})
            if group_name in groups:
                del groups[group_name]
            self.main_app.delete_contrast_group_from_db(folder, group_name)
            if getattr(self.main_app, 'current_contrast_group', None) == group_name:
                self.main_app.exit_contrast_group_mode()
            self.refresh_list()

class ComboSlotWidget(QGroupBox):
    doubleClicked = pyqtSignal(object)
    
    def __init__(self, title="Slot", parent=None):
        super().__init__(title, parent)
        self.setFixedSize(115, 150)
        self.layout = QVBoxLayout(self)
        
        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)         
        
        self.text_label = QLabel("空")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        self.text_label.setStyleSheet("font-size: 11px; color: #CCCCCC; border: none;")
        self.text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        
        self.layout.addWidget(self.img_label)
        self.layout.addWidget(self.text_label)
        
        self.current_lora = None
        self.set_lora(None)

    def set_lora(self, lora_name, thumb_path=None):
        self.current_lora = lora_name
        if not lora_name:
            self.text_label.setText("空")
            self.img_label.clear()
            self.setStyleSheet("QGroupBox { border: 2px dashed #757575; border-radius: 5px; color: #9E9E9E; font-weight: bold; }")
        elif lora_name == "X":
            self.text_label.setText("X (任意)")
            self.img_label.clear()
            self.img_label.setText("❌")
            self.img_label.setStyleSheet("font-size: 36px; border: none;")
            self.setStyleSheet("QGroupBox { border: 2px solid #F44336; border-radius: 5px; color: #F44336; font-weight: bold; }")
        else:
            self.text_label.setText(lora_name)
            self.img_label.setStyleSheet("border: none;")
            self.setStyleSheet("QGroupBox { border: 2px solid #4CAF50; border-radius: 5px; color: #4CAF50; font-weight: bold; }")
            if thumb_path and os.path.exists(thumb_path):
                pixmap = QPixmap(thumb_path).scaled(80, 80, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.img_label.setPixmap(pixmap)
            else:
                self.img_label.setText("📦")
                self.img_label.setStyleSheet("font-size: 36px; border: none;")

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self)
        super().mouseDoubleClickEvent(event)

class DraggableLoraListWidget(QListWidget):
    itemSwapped = pyqtSignal(int, int)
    itemMoved = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setSpacing(10)
        self.setWordWrap(True)               
        
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        
        self.is_sort_mode = False
        self.custom_drop_idx = None
        self.custom_swap_item = None

    def startDrag(self, supportedActions):
        if not self.is_sort_mode: return
        item = self.currentItem()
        if self.row(item) <= 1: return 
        
        drag = QDrag(self)
        mimeData = self.model().mimeData(self.selectedIndexes())
        drag.setMimeData(mimeData)
        drag.setPixmap(QPixmap(0, 0))           
        drag.exec(supportedActions, Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        if self.is_sort_mode: event.accept()
        else: event.ignore()

    def dragMoveEvent(self, event):
        if not self.is_sort_mode:
            event.ignore()
            return
            
        pos = event.position().toPoint()
        target_item = self.itemAt(pos)
        target_idx = self.row(target_item) if target_item else self.count()
        
        self.custom_drop_idx = None
        self.custom_swap_item = None
        
        if target_idx <= 1 and target_item is not None:
            self.viewport().update()
            event.ignore()
            return

        event.accept()
        
        if target_item and target_item != self.currentItem():
            rect = self.visualItemRect(target_item)
            width = rect.width()
            center_zone_left = rect.left() + width * 0.25
            center_zone_right = rect.right() - width * 0.25
            if center_zone_left < pos.x() < center_zone_right:
                self.custom_swap_item = target_item
        
        if not self.custom_swap_item:
            if target_item:
                rect = self.visualItemRect(target_item)
                if pos.x() > rect.center().x():
                    self.custom_drop_idx = target_idx + 1
                else:
                    self.custom_drop_idx = target_idx
            else:
                self.custom_drop_idx = self.count()

        if self.custom_drop_idx is not None and self.custom_drop_idx <= 1:
            self.custom_drop_idx = 2

        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not self.is_sort_mode:
            event.ignore()
            return
            
        source_item = self.currentItem()
        source_idx = self.row(source_item)
        
        if self.custom_swap_item is not None:
            target_idx = self.row(self.custom_swap_item)
            self.custom_drop_idx = None
            self.custom_swap_item = None
            self.viewport().update()
            event.ignore()
            self.itemSwapped.emit(source_idx, target_idx)
            return
            
        if self.custom_drop_idx is not None:
            drop_idx = self.custom_drop_idx
            self.custom_drop_idx = None
            self.viewport().update()
            event.ignore()
            if drop_idx > source_idx:
                drop_idx -= 1
            if drop_idx != source_idx:
                self.itemMoved.emit(source_idx, drop_idx)
            return
            
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.viewport().update()
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.is_sort_mode: return
        
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        if self.custom_swap_item is not None:
            rect = self.visualItemRect(self.custom_swap_item)
            pen_dash = QPen(QColor("#4CAF50"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen_dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            
            cx, cy = rect.center().x(), rect.center().y()
            painter.setBrush(QBrush(QColor("#4CAF50")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(cx - 15, cy - 10, 20, 4)
            poly_right = QPolygon([QPoint(cx + 5, cy - 15), QPoint(cx + 5, cy - 5), QPoint(cx + 15, cy - 10)])
            painter.drawPolygon(poly_right)
            painter.drawRect(cx - 5, cy + 6, 20, 4)
            poly_left = QPolygon([QPoint(cx - 5, cy + 1), QPoint(cx - 5, cy + 11), QPoint(cx - 15, cy + 6)])
            painter.drawPolygon(poly_left)
            
        elif self.custom_drop_idx is not None:
            idx = self.custom_drop_idx
            item_left = self.item(idx - 1) if idx > 0 else None
            item_right = self.item(idx) if idx < self.count() else None
            
            rect_left = self.visualItemRect(item_left) if item_left else None
            rect_right = self.visualItemRect(item_right) if item_right else None
            
            spacing = self.spacing()
            if rect_left and rect_right:
                if abs(rect_left.y() - rect_right.y()) < 10:
                    line_x = (rect_left.right() + rect_right.left()) // 2
                    line_y1, line_y2 = min(rect_left.top(), rect_right.top()), max(rect_left.bottom(), rect_right.bottom())
                else:
                    line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            elif rect_left:
                line_x, line_y1, line_y2 = rect_left.right() + spacing // 2, rect_left.top(), rect_left.bottom()
            elif rect_right:
                line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            else:
                painter.end()
                return
                
            pen_line = QPen(QColor("#FF9800"), 3, Qt.PenStyle.SolidLine)
            painter.setPen(pen_line)
            painter.drawLine(line_x, line_y1, line_x, line_y2)
            
        painter.end()

class DraggablePoseListWidget(QListWidget):
    itemSwapped = pyqtSignal(int, int)
    itemMoved = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setSpacing(10)
        self.setWordWrap(True)
        
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        
        self.custom_drop_idx = None
        self.custom_swap_item = None

    def startDrag(self, supportedActions):
        drag = QDrag(self)
        mimeData = self.model().mimeData(self.selectedIndexes())
        drag.setMimeData(mimeData)
        drag.setPixmap(QPixmap(0, 0))           
        drag.exec(supportedActions, Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        event.accept()

    def dragMoveEvent(self, event):
        pos = event.position().toPoint()
        target_item = self.itemAt(pos)
        target_idx = self.row(target_item) if target_item else self.count()
        
        self.custom_drop_idx = None
        self.custom_swap_item = None
        
        event.accept()
        
        if target_item and target_item != self.currentItem():
            rect = self.visualItemRect(target_item)
            width = rect.width()
            if rect.left() + width * 0.25 < pos.x() < rect.right() - width * 0.25:
                self.custom_swap_item = target_item
        
        if not self.custom_swap_item:
            if target_item:
                rect = self.visualItemRect(target_item)
                if pos.x() > rect.center().x():
                    self.custom_drop_idx = target_idx + 1
                else:
                    self.custom_drop_idx = target_idx
            else:
                self.custom_drop_idx = self.count()

        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        source_item = self.currentItem()
        if not source_item: return
        source_idx = self.row(source_item)
        
        if self.custom_swap_item is not None:
            target_idx = self.row(self.custom_swap_item)
            self.custom_drop_idx = None
            self.custom_swap_item = None
            self.viewport().update()
            event.ignore()
            self.itemSwapped.emit(source_idx, target_idx)
            return
            
        if self.custom_drop_idx is not None:
            drop_idx = self.custom_drop_idx
            self.custom_drop_idx = None
            self.viewport().update()
            event.ignore()
            if drop_idx > source_idx:
                drop_idx -= 1
            if drop_idx != source_idx:
                self.itemMoved.emit(source_idx, drop_idx)
            return
            
        self.custom_drop_idx = None
        self.custom_swap_item = None
        self.viewport().update()
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        groups = {}
        for i in range(self.count()):
            item = self.item(i)
            group_id = item.data(Qt.ItemDataRole.UserRole + 5)
            if group_id is not None:
                rect = self.visualItemRect(item)
                if rect.isValid():                     
                    if group_id not in groups:
                        groups[group_id] = QRect(rect)
                    else:
                        groups[group_id] = groups[group_id].united(rect)
                        
        if groups:
            colors = ["#E91E63", "#00BCD4", "#4CAF50", "#FF9800", "#9C27B0", "#2196F3"]
            for gid, rect in groups.items():
                if rect.width() > 0 and rect.height() > 0:
                    rect.setLeft(5)
                    rect.setRight(self.viewport().width() - 5)
                    rect.adjust(-5, -5, 5, 5)        
                    
                    color = QColor(colors[int(gid) % len(colors)])
                    pen = QPen(color, 2, Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                    
                    bg_color = QColor(color)
                    bg_color.setAlpha(15)                  
                    painter.setBrush(QBrush(bg_color))
                    painter.drawRoundedRect(rect, 8, 8)
        
        if self.custom_swap_item is not None:
            rect = self.visualItemRect(self.custom_swap_item)
            pen_dash = QPen(QColor("#4CAF50"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen_dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            
            cx, cy = rect.center().x(), rect.center().y()
            painter.setBrush(QBrush(QColor("#4CAF50")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(cx - 15, cy - 10, 20, 4)
            poly_right = QPolygon([QPoint(cx + 5, cy - 15), QPoint(cx + 5, cy - 5), QPoint(cx + 15, cy - 10)])
            painter.drawPolygon(poly_right)
            painter.drawRect(cx - 5, cy + 6, 20, 4)
            poly_left = QPolygon([QPoint(cx - 5, cy + 1), QPoint(cx - 5, cy + 11), QPoint(cx - 15, cy + 6)])
            painter.drawPolygon(poly_left)
            
        elif self.custom_drop_idx is not None:
            idx = self.custom_drop_idx
            item_left = self.item(idx - 1) if idx > 0 else None
            item_right = self.item(idx) if idx < self.count() else None
            
            rect_left = self.visualItemRect(item_left) if item_left else None
            rect_right = self.visualItemRect(item_right) if item_right else None
            
            spacing = self.spacing()
            if rect_left and rect_right:
                if abs(rect_left.y() - rect_right.y()) < 10:
                    line_x = (rect_left.right() + rect_right.left()) // 2
                    line_y1, line_y2 = min(rect_left.top(), rect_right.top()), max(rect_left.bottom(), rect_right.bottom())
                else:
                    line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            elif rect_left:
                line_x, line_y1, line_y2 = rect_left.right() + spacing // 2, rect_left.top(), rect_left.bottom()
            elif rect_right:
                line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            else:
                painter.end()
                return
                
            pen_line = QPen(QColor("#FF9800"), 3, Qt.PenStyle.SolidLine)
            painter.setPen(pen_line)
            painter.drawLine(line_x, line_y1, line_x, line_y2)
            
        painter.end()

class PoseManagerDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("全局姿势库 (跨文件夹共享)")
        self.resize(800, 600)
        
        self.setModal(False)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        
        layout = QVBoxLayout(self)
        
        toolbar = QHBoxLayout()
        self.shrink_btn = QPushButton("缩小挂载")
        self.shrink_btn.setCheckable(True)
        self.shrink_btn.setStyleSheet("""
            QPushButton:checked { background-color: #F44336; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
        """)
        self.shrink_btn.clicked.connect(self.on_shrink_toggled)
        toolbar.addWidget(self.shrink_btn)
        
        tip_lbl = QLabel("此处展示的所有图片为全局共享，您可以自由拖拽交换或插入。双击图片可直接移除。")
        tip_lbl.setStyleSheet("color: #888;")
        toolbar.addWidget(tip_lbl)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        
        self.list_widget = DraggablePoseListWidget()
        self.list_widget.itemSwapped.connect(self.on_item_swapped)
        self.list_widget.itemMoved.connect(self.on_item_moved)
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)
        
        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self.show_context_menu)
        
        self.list_widget.setStyleSheet("""
            QListWidget::item {
                border: 1px solid #555555;
                border-radius: 6px;
                padding: 5px;
                background-color: transparent;
            }
            QListWidget::item:hover {
                border: 1px solid #E91E63;
                background-color: rgba(233, 30, 99, 0.1);
            }
            QListWidget::item:selected {
                border: 2px solid #E91E63;
                background-color: rgba(233, 30, 99, 0.15);
            }
        """)
        layout.addWidget(self.list_widget)
        self.load_poses()

    def load_poses(self):
        self.list_widget.clear()
        poses = self.main_app.get_global_poses()
        
        max_w, max_h = 0, 0
        thumb_percent = self.main_app.thumb_percent
        
        valid_poses = []
        for path in poses:
            if os.path.exists(path):
                valid_poses.append(path)
            else:
                self.main_app.remove_global_pose(path)
                
        for index, path in enumerate(valid_poses):
            pixmap = QPixmap(path)
            if pixmap.isNull(): continue
            
            target_width = int(pixmap.width() * (thumb_percent / 100.0))
            target_height = int(pixmap.height() * (thumb_percent / 100.0))
            scaled_pixmap = pixmap.scaled(
                target_width, target_height, 
                Qt.AspectRatioMode.KeepAspectRatio, 
                Qt.TransformationMode.SmoothTransformation
            )
            
            max_w = max(max_w, scaled_pixmap.width())
            max_h = max(max_h, scaled_pixmap.height())
            
            icon = QIcon(scaled_pixmap)
            
            display_name = f"NO.{index + 1:04d}"
            
            item = QListWidgetItem(icon, display_name)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.list_widget.addItem(item)
            
        if max_w > 0 and max_h > 0:
            self.list_widget.setIconSize(QSize(max_w, max_h))

    def on_item_swapped(self, idx1, idx2):
        if idx1 > idx2: idx1, idx2 = idx2, idx1
        item2 = self.list_widget.takeItem(idx2)
        item1 = self.list_widget.takeItem(idx1)
        self.list_widget.insertItem(idx1, item2)
        self.list_widget.insertItem(idx2, item1)
        item1.setSelected(True)
        self.save_order()

    def on_item_moved(self, src_idx, dest_idx):
        item = self.list_widget.takeItem(src_idx)
        self.list_widget.insertItem(dest_idx, item)
        item.setSelected(True)
        self.save_order()
        
    def on_item_double_clicked(self, item):
        reply = QMessageBox.question(self, "确认", "是否将此图片从全局姿势库中移除？\n(这不会删除您的本地物理图片)",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            path = item.data(Qt.ItemDataRole.UserRole)
            self.main_app.remove_global_pose(path)
            self.list_widget.takeItem(self.list_widget.row(item))
            self.save_order()
            self.load_poses()                                 

    def show_context_menu(self, pos):
        item = self.list_widget.itemAt(pos)
        if not item: return
        
        menu = QMenu(self)
        delete_action = menu.addAction("❌ 从全局姿势库移除")
        open_dir_action = menu.addAction("📁 打开本地目录并选中图片")
        
        action = menu.exec(self.list_widget.mapToGlobal(pos))
        
        if not action:
            return
        
        if action == delete_action:
            path = item.data(Qt.ItemDataRole.UserRole)
            self.main_app.remove_global_pose(path)
            self.list_widget.takeItem(self.list_widget.row(item))
            self.save_order()
            self.load_poses()                 
        elif action == open_dir_action:
            path = item.data(Qt.ItemDataRole.UserRole)
            file_path = os.path.normpath(path)
            try:
                if sys.platform == 'win32':
                    subprocess.Popen(f'explorer /select,"{file_path}"')
                elif sys.platform == 'darwin':
                    subprocess.Popen(['open', '-R', file_path])
                else:
                    import webbrowser
                    webbrowser.open('file://' + os.path.dirname(file_path))
            except Exception as e:
                QMessageBox.warning(self, "错误", f"无法打开本地目录: {str(e)}")

    def save_order(self):
        paths = []
        for i in range(self.list_widget.count()):
            paths.append(self.list_widget.item(i).data(Qt.ItemDataRole.UserRole))
        self.main_app.save_global_poses_order(paths)

    def on_shrink_toggled(self, checked):
        if not hasattr(self, 'base_title'):
            self.base_title = self.windowTitle().replace("🔽 ", "").replace("🔼 ", "")
            self.original_height = self.height()

        if checked:
            self.shrink_btn.setText("🔽 展开")
            self.setWindowTitle("🔽 " + self.base_title + " (已挂载)")
            self.list_widget.hide()
            self.setMinimumHeight(0)
            self.resize(self.width(), 80)          
        else:
            self.shrink_btn.setText("缩小挂载")
            self.setWindowTitle(self.base_title)
            self.list_widget.show()
            self.setMinimumHeight(200)
            self.resize(self.width(), self.original_height)

class LoraSelectionDialog(QDialog):
    def __init__(self, sorted_loras, main_app, disabled_loras=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("双击选择 Lora")
        self.resize(750, 600)
        self.main_app = main_app
        self.disabled_loras = disabled_loras or set()                              
        self.selected_lora = None
        
        layout = QVBoxLayout(self)
        
        toolbar_layout = QHBoxLayout()
        self.sort_btn = QPushButton("Lora 排序")
        self.sort_btn.setCheckable(True)
        self.sort_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #FF9800;
                color: white;
                font-weight: bold;
                border-radius: 4px;
                padding: 8px 15px;
            }
            QPushButton {
                background-color: #757575;
                color: white;
                font-weight: bold;
                border-radius: 4px;
                padding: 8px 15px;
            }
        """)
        self.sort_btn.clicked.connect(self.toggle_sort_mode)
        toolbar_layout.addWidget(self.sort_btn)
        
        tip_label = QLabel("开启后可拖拽矩形框重排（空和X选项位置固定）")
        tip_label.setStyleSheet("color: #888888; font-size: 12px; margin-left: 10px;")
        toolbar_layout.addWidget(tip_label)
        toolbar_layout.addStretch()
        layout.addLayout(toolbar_layout)

        self.list_widget = DraggableLoraListWidget()
        self.list_widget.setIconSize(QSize(130, 130)) 
        
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)
        self.list_widget.itemSwapped.connect(self.on_item_swapped)
        self.list_widget.itemMoved.connect(self.on_item_moved)
        
        self.list_widget.setStyleSheet("""
            QListWidget::item {
                border: 1px solid #555555;
                border-radius: 6px;
                padding: 5px;
                background-color: transparent;
            }
            QListWidget::item:hover {
                border: 1px solid #4CAF50;
                background-color: rgba(76, 175, 80, 0.1);
            }
            QListWidget::item:selected {
                border: 2px solid #2196F3;
                background-color: rgba(33, 150, 243, 0.15);
            }
            QListWidget::item:disabled {
                border: 2px solid #F44336;
                background-color: rgba(244, 67, 54, 0.05);
                color: #F44336;
            }
        """)
        layout.addWidget(self.list_widget)
        
        def create_uniform_icon(text_or_emoji):
            pix = QPixmap(130, 130)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            painter.setFont(QFont("Segoe UI Emoji", 50))
            painter.setPen(QColor("#9E9E9E"))
            painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text_or_emoji)
            painter.end()
            return QIcon(pix)

        item_empty = QListWidgetItem(create_uniform_icon("🚫"), "空 (清除)")
        item_empty.setData(Qt.ItemDataRole.UserRole, None)
        item_empty.setSizeHint(QSize(140, 175)) 
        self.list_widget.addItem(item_empty)
        
        item_x = QListWidgetItem(create_uniform_icon("❌"), "X (任意)")
        item_x.setData(Qt.ItemDataRole.UserRole, "X")
        item_x.setSizeHint(QSize(140, 175)) 
        self.list_widget.addItem(item_x)
        
        for lora in sorted_loras:
            is_disabled = lora in self.disabled_loras              
            
            thumb_path = self.main_app.get_lora_thumb_from_db(lora)
            if thumb_path and os.path.exists(thumb_path):
                pix = QPixmap(130, 130)
                pix.fill(Qt.GlobalColor.transparent)
                src_pix = QPixmap(thumb_path).scaled(130, 130, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                painter = QPainter(pix)
                x = (130 - src_pix.width()) // 2
                y = (130 - src_pix.height()) // 2
                painter.drawPixmap(x, y, src_pix)
                
                if is_disabled:
                    painter.setPen(QPen(QColor("#F44336"), 6))
                    painter.setBrush(QBrush(QColor(244, 67, 54, 40)))
                    painter.drawRect(3, 3, 124, 124)
                painter.end()
                icon = QIcon(pix)
            else:
                pix = QPixmap(130, 130)
                pix.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pix)
                painter.setFont(QFont("Segoe UI Emoji", 50))
                painter.setPen(QColor("#F44336") if is_disabled else QColor("#9E9E9E"))
                painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "📦")
                
                if is_disabled:
                    painter.setPen(QPen(QColor("#F44336"), 6))
                    painter.setBrush(QBrush(QColor(244, 67, 54, 40)))
                    painter.drawRect(3, 3, 124, 124)
                    
                painter.end()
                icon = QIcon(pix)
            
            item = QListWidgetItem(icon, lora)
            item.setData(Qt.ItemDataRole.UserRole, lora)
            item.setSizeHint(QSize(140, 175)) 
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            
            if is_disabled:
                item.setToolTip(f"{lora}\n(排序越界，不可选！必须遵从优先级递减原则)")
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsDragEnabled)
            else:
                item.setToolTip(lora)
            
            self.list_widget.addItem(item)
            
    def save_current_order(self):
        current_order = []
        for i in range(2, self.list_widget.count()):
            item = self.list_widget.item(i)
            lora_name = item.data(Qt.ItemDataRole.UserRole)
            if lora_name:
                current_order.append(lora_name)
        self.main_app.save_folder_lora_order(self.main_app.current_folder, current_order)
        
        parent_dialog = self.parent()
        if hasattr(parent_dialog, 'sorted_loras'):
            parent_dialog.sorted_loras = current_order
            parent_dialog.lora_weights = {name: i for i, name in enumerate(current_order)}
        
    def closeEvent(self, event):
        self.save_current_order()            
        super().closeEvent(event)
        
    def accept(self):
        self.save_current_order()          
        super().accept()

    def toggle_sort_mode(self):
        self.list_widget.is_sort_mode = self.sort_btn.isChecked()
        if not self.list_widget.is_sort_mode:
            self.save_current_order()

    def on_item_swapped(self, idx1, idx2):
        if idx1 > idx2:
            idx1, idx2 = idx2, idx1
        item2 = self.list_widget.takeItem(idx2)
        item1 = self.list_widget.takeItem(idx1)
        self.list_widget.insertItem(idx1, item2)
        self.list_widget.insertItem(idx2, item1)
        item1.setSelected(True)

    def on_item_moved(self, src_idx, dest_idx):
        item = self.list_widget.takeItem(src_idx)
        self.list_widget.insertItem(dest_idx, item)
        item.setSelected(True)
        
    def on_item_double_clicked(self, item):
        if self.sort_btn.isChecked(): return 
        self.selected_lora = item.data(Qt.ItemDataRole.UserRole)
        self.accept()

class LoraCombinationDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("Lora 组合对抗与记录中心")
        self.setFixedSize(920, 520)
        
        self.sorted_loras, self.lora_weights = self.extract_and_sort_loras()
        
        layout = QVBoxLayout(self)
        
        self.label_top = QLabel("<b>⭐ 当前最高优先级的 Lora 组合记录：</b> (点击下方格子亦可直接覆写修改)")
        self.label_top.setStyleSheet("font-size: 14px; color: #4CAF50;")
        layout.addWidget(self.label_top)
        
        self.record_slots = []
        record_layout = QHBoxLayout()
        for i in range(7):
            slot = ComboSlotWidget(f"记录 {i+1}", self)
            slot.doubleClicked.connect(self.on_record_slot_clicked)
            record_layout.addWidget(slot)
            self.record_slots.append(slot)
        layout.addLayout(record_layout)
        
        self.line = QFrame()
        self.line.setFrameShape(QFrame.Shape.HLine)
        self.line.setStyleSheet("color: #555555; margin: 15px 0;")
        layout.addWidget(self.line)
        
        self.label_bottom = QLabel("<b>⚔️ 尝试录入新组合：</b> (双击格子选择。依据算法，组合优先级需不低于当前记录才能覆盖上方)")
        self.label_bottom.setStyleSheet("font-size: 14px; color: #FF9800;")
        layout.addWidget(self.label_bottom)
        
        self.input_slots = []
        input_layout = QHBoxLayout()
        for i in range(7):
            slot = ComboSlotWidget(f"槽位 {i+1}", self)
            slot.doubleClicked.connect(self.on_input_slot_clicked)
            input_layout.addWidget(slot)
            self.input_slots.append(slot)
        layout.addLayout(input_layout)
        
        btn_layout = QHBoxLayout()
        
        self.shrink_btn = QPushButton("缩小挂载")
        self.shrink_btn.setCheckable(True)
        self.shrink_btn.setStyleSheet("""
            QPushButton:checked { background-color: #FF9800; color: white; font-weight: bold; border-radius: 4px; padding: 12px 20px; font-size: 15px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 12px 20px; font-size: 15px; }
        """)
        self.shrink_btn.clicked.connect(self.on_shrink_toggled)
        btn_layout.addWidget(self.shrink_btn)
        
        self.absorb_btn = QPushButton("一键吸入")
        self.absorb_btn.setStyleSheet("""
            QPushButton { background-color: #4CAF50; color: white; font-weight: bold; border-radius: 4px; padding: 12px 30px; font-size: 15px; }
            QPushButton:hover { background-color: #388E3C; }
        """)
        self.absorb_btn.clicked.connect(self.on_absorb_record)

        self.submit_btn = QPushButton("比对优先级并提交组合")
        self.submit_btn.setStyleSheet("""
            QPushButton { background-color: #2196F3; color: white; font-weight: bold; border-radius: 4px; padding: 12px 40px; font-size: 15px; }
            QPushButton:hover { background-color: #1976D2; }
        """)
        self.submit_btn.clicked.connect(self.on_submit)
        
        self.sync_search_btn = QPushButton("同步到检索窗")
        self.sync_search_btn.setStyleSheet("""
            QPushButton { background-color: #9C27B0; color: white; font-weight: bold; border-radius: 4px; padding: 12px 40px; font-size: 15px; }
            QPushButton:hover { background-color: #7B1FA2; }
        """)
        self.sync_search_btn.clicked.connect(self.on_sync_search)

        btn_layout.addStretch()
        btn_layout.addWidget(self.absorb_btn)                      
        btn_layout.addWidget(self.submit_btn)
        btn_layout.addWidget(self.sync_search_btn) 
        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        
        self.load_record()
        self.export_current_state_for_main()                     

    def export_current_state_for_main(self):
        try:
            import json
            import os
            sorted_loras_data = []
            for lora in self.sorted_loras:
                thumb = self.main_app.get_lora_thumb_from_db(lora) if lora and lora != "X" else None
                sorted_loras_data.append({"name": lora, "thumb": thumb})
                
            input_combo = [slot.current_lora for slot in self.input_slots if slot.current_lora and slot.current_lora not in ("X", "空")]
            
            data = {
                "sorted_loras": sorted_loras_data,
                "current_input": input_combo
            }
            with open("lora_sync_state.json", "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print("导出联动状态给 main.py 失败:", e)

    def on_shrink_toggled(self, checked):
        if not hasattr(self, 'base_title'):
            self.base_title = self.windowTitle().replace("🔽 ", "").replace("🔼 ", "")
            self.original_height = self.height()
            self.original_width = self.width()          

        if checked:
            self.shrink_btn.setText("🔽 展开")
            self.setWindowTitle("🔽 " + self.base_title + " (已挂载)")
            
            for slot in self.record_slots: slot.hide()
            for slot in self.input_slots: slot.hide()
            self.label_top.hide()
            self.label_bottom.hide()
            self.line.hide()
            
            self.layout().setContentsMargins(2, 2, 2, 2)
            
            slim_css = "QPushButton { color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; font-size: 12px; }"
            self.shrink_btn.setStyleSheet(slim_css + "QPushButton { background-color: #FF9800; }")
            self.absorb_btn.setStyleSheet(slim_css + "QPushButton { background-color: #4CAF50; }")
            self.submit_btn.setStyleSheet(slim_css + "QPushButton { background-color: #2196F3; }")
            self.sync_search_btn.setStyleSheet(slim_css + "QPushButton { background-color: #9C27B0; }")
            
            self.absorb_btn.setText("吸入")
            self.submit_btn.setText("提交比对")
            self.sync_search_btn.setText("同步检索")

            target_h = 45 
            target_w = self.original_width // 2
            
            self.setFixedSize(target_w, target_h)
        else:
            self.shrink_btn.setText("缩小挂载")
            self.setWindowTitle(self.base_title)
            
            for slot in self.record_slots: slot.show()
            for slot in self.input_slots: slot.show()
            self.label_top.show()
            self.label_bottom.show()
            self.line.show()
            
            self.layout().setContentsMargins(11, 11, 11, 11)
            
            self.shrink_btn.setStyleSheet("QPushButton:checked { background-color: #FF9800; color: white; font-weight: bold; border-radius: 4px; padding: 12px 20px; font-size: 15px; } QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 12px 20px; font-size: 15px; }")
            self.absorb_btn.setStyleSheet("QPushButton { background-color: #4CAF50; color: white; font-weight: bold; border-radius: 4px; padding: 12px 30px; font-size: 15px; } QPushButton:hover { background-color: #388E3C; }")
            self.submit_btn.setStyleSheet("QPushButton { background-color: #2196F3; color: white; font-weight: bold; border-radius: 4px; padding: 12px 40px; font-size: 15px; } QPushButton:hover { background-color: #1976D2; }")
            self.sync_search_btn.setStyleSheet("QPushButton { background-color: #9C27B0; color: white; font-weight: bold; border-radius: 4px; padding: 12px 40px; font-size: 15px; } QPushButton:hover { background-color: #7B1FA2; }")

            self.absorb_btn.setText("一键吸入")
            self.submit_btn.setText("比对优先级并提交组合")
            self.sync_search_btn.setText("同步到检索窗")
            
            self.setFixedSize(self.original_width, self.original_height)

    def extract_and_sort_loras(self):
        lora_mtimes = {}
        folder = self.main_app.current_folder
        
        if not folder or not os.path.exists(folder):
            return [], {}
        
        states = self.main_app.folder_states.get(folder, {})
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        for f in files:
            if states.get(f, 0) == -1:             
                continue
            path = os.path.join(folder, f)
            mtime = os.path.getmtime(path)
            loras = self.main_app._get_image_loras(path)
            for n, w in loras:
                if n not in lora_mtimes or mtime > lora_mtimes[n]:
                    lora_mtimes[n] = mtime                  
                    
        sorted_loras = sorted(lora_mtimes.keys(), key=lambda x: lora_mtimes[x])
        
        custom_order = self.main_app.get_folder_lora_order(folder)
        if custom_order:
            order_dict = {name: i for i, name in enumerate(custom_order)}
            sorted_loras.sort(key=lambda x: order_dict.get(x, 999999))
        
        lora_weights = {name: i for i, name in enumerate(sorted_loras)}
        return sorted_loras, lora_weights

    def load_record(self):
        record = self.main_app.get_lora_combo_record(self.main_app.current_folder)
        for i in range(7):
            lora_name = record[i] if i < len(record) else None
            thumb = self.main_app.get_lora_thumb_from_db(lora_name) if lora_name and lora_name != "X" else None
            self.record_slots[i].set_lora(lora_name, thumb)

    def get_disabled_loras(self, slot_widget, slots_list):
        disabled = set()
        if slot_widget not in slots_list:
            return disabled
            
        k = slots_list.index(slot_widget)
        min_allowed = -1
        max_allowed = len(self.sorted_loras)

        for i in range(k):
            name = slots_list[i].current_lora
            if name and name != "X" and name in self.lora_weights:
                min_allowed = max(min_allowed, self.lora_weights[name])

        for i in range(k+1, len(slots_list)):
            name = slots_list[i].current_lora
            if name and name != "X" and name in self.lora_weights:
                max_allowed = min(max_allowed, self.lora_weights[name])

        for lora, idx in self.lora_weights.items():
            if idx <= min_allowed or idx >= max_allowed:
                disabled.add(lora)
                
        return disabled

    def on_record_slot_clicked(self, slot_widget):
        disabled_loras = self.get_disabled_loras(slot_widget, self.record_slots)
        dialog = LoraSelectionDialog(self.sorted_loras, self.main_app, disabled_loras, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            lora = dialog.selected_lora
            thumb = self.main_app.get_lora_thumb_from_db(lora) if lora and lora != "X" else None
            slot_widget.set_lora(lora, thumb)
            self.save_record_from_ui()

    def on_input_slot_clicked(self, slot_widget):
        disabled_loras = self.get_disabled_loras(slot_widget, self.input_slots)
        dialog = LoraSelectionDialog(self.sorted_loras, self.main_app, disabled_loras, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            lora = dialog.selected_lora
            thumb = self.main_app.get_lora_thumb_from_db(lora) if lora and lora != "X" else None
            slot_widget.set_lora(lora, thumb)
            self.export_current_state_for_main()                               

    def get_combo_score(self, combo_list):
        score_tuple = []
        
        for item in combo_list:
            if not item:
                score_tuple.append(-2)              
            elif item == 'X':
                score_tuple.append(-1)                
            elif item in self.lora_weights:
                score_tuple.append(self.lora_weights[item])
            else:
                score_tuple.append(-3)         
                
        return tuple(score_tuple)

    def save_record_from_ui(self):
        new_record = [slot.current_lora for slot in self.record_slots]
        self.main_app.save_lora_combo_record(self.main_app.current_folder, new_record)

    def on_absorb_record(self):
        for i in range(7):
            lora_name = self.record_slots[i].current_lora
            thumb = self.main_app.get_lora_thumb_from_db(lora_name) if lora_name and lora_name != "X" else None
            self.input_slots[i].set_lora(lora_name, thumb)

    def on_submit(self):
        input_combo = [slot.current_lora for slot in self.input_slots]
        record_combo = [slot.current_lora for slot in self.record_slots]
        
        input_score = self.get_combo_score(input_combo)
        record_score = self.get_combo_score(record_combo)
        
        if input_score >= record_score:
            self.main_app.save_lora_combo_record(self.main_app.current_folder, input_combo)
            self.load_record()
            QMessageBox.information(self, "成功", "该组合的评分权重优于或等于原记录，已成功制霸并覆写！")
            for slot in self.input_slots:
                slot.set_lora(None)
        else:
            QMessageBox.warning(self, "被拒绝", "新组合的优先级低于当前已保存的记录（算法判定其为劣势配方），无法覆盖！")

        if input_score >= record_score:
            self.main_app.save_lora_combo_record(self.main_app.current_folder, input_combo)
            self.load_record()
            QMessageBox.information(self, "成功", "该组合的评分权重优于或等于原记录，已成功制霸并覆写！")
            for slot in self.input_slots:
                slot.set_lora(None)
        else:
            QMessageBox.warning(self, "被拒绝", "新组合的优先级低于当前已保存的记录（算法判定其为劣势配方），无法覆盖！")

    def on_sync_search(self):
        was_open = hasattr(self.main_app, 'lora_search_win') and self.main_app.lora_search_win.isVisible()
        
        if not was_open:
            self.main_app.open_search_dialog()
            
        if not hasattr(self.main_app, 'lora_search_win') or not self.main_app.lora_search_win.isVisible():
            return
            
        search_win = self.main_app.lora_search_win
        
        for i in range(min(6, len(self.input_slots))):
            lora_name = self.input_slots[i].current_lora
            combo, line_edit = search_win.rows[i]                   
            
            if not lora_name:
                combo.setCurrentText("")        
            elif lora_name == "X":
                combo.setCurrentText("X")        
            else:
                combo.setCurrentText(lora_name)                  
                
        search_win.raise_()
        search_win.activateWindow()
        
        if not was_open:
            combo_rect = self.geometry()
            new_x = combo_rect.right() + 20
            new_y = combo_rect.top()
            search_win.move(new_x, new_y)
        
        QMessageBox.information(self, "同步完成", "已将当前配置自动同步至检索面板！\n您现在可以直接点击紫色的【计算并在图库中标记】按钮。")

class ComboListDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("绿标 Lora 组合列表")
        self.resize(850, 650)
        
        self.setModal(False)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

        self.layout = QVBoxLayout(self)

        ctrl_layout = QHBoxLayout()
        
        ctrl_layout.addWidget(QLabel("展示组合数:"))
        self.combo_box = QComboBox()
        self.combo_box.addItems(["2", "3", "4", "5", "6"])
        self.combo_box.setCurrentText("4")          
        self.combo_box.setStyleSheet("padding: 5px; font-weight: bold;")
        ctrl_layout.addWidget(self.combo_box)

        self.compat_cb = QCheckBox("向上兼容 (如选4则同时分段展示2、3和4的组合)")
        self.compat_cb.setChecked(True)
        self.compat_cb.setStyleSheet("font-weight: bold; color: #4CAF50; margin-left: 10px;")
        ctrl_layout.addWidget(self.compat_cb)
        
        ctrl_layout.addStretch()

        self.gen_btn = QPushButton("生成列表")
        self.gen_btn.setStyleSheet("background-color: #2196F3; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.gen_btn.clicked.connect(self.generate_list)
        ctrl_layout.addWidget(self.gen_btn)

        self.save_btn = QPushButton("另存为 (JSON)")
        self.save_btn.setStyleSheet("background-color: #9C27B0; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.save_btn.clicked.connect(self.save_list)
        ctrl_layout.addWidget(self.save_btn)

        self.load_btn = QPushButton("读取 (JSON)")
        self.load_btn.setStyleSheet("background-color: #FF9800; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.load_btn.clicked.connect(self.load_list)
        ctrl_layout.addWidget(self.load_btn)
        
        self.shrink_btn = QPushButton("缩小挂载")
        self.shrink_btn.setCheckable(True)
        self.shrink_btn.setStyleSheet("""
            QPushButton:checked { background-color: #F44336; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
        """)
        self.shrink_btn.clicked.connect(self.on_shrink_toggled)
        ctrl_layout.addWidget(self.shrink_btn)

        self.layout.addLayout(ctrl_layout)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #555555; margin: 10px 0;")
        self.layout.addWidget(line)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_widget = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_widget)
        self.scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll_area.setWidget(self.scroll_widget)
        self.layout.addWidget(self.scroll_area)

        self.current_combos = {}            
        self.folder_path = self.main_app.current_folder              
        
        history = getattr(self.main_app, 'folder_combo_list_history', {}).get(self.folder_path)
        if history:
            self.combo_box.setCurrentText(history.get('combo_text', '4'))
            self.compat_cb.setChecked(history.get('is_compat', True))
            self.current_combos = history.get('combos', {})
            if self.current_combos:
                self.render_combos()

    def on_shrink_toggled(self, checked):
        if not hasattr(self, 'base_title'):
            self.base_title = self.windowTitle().replace("🔽 ", "").replace("🔼 ", "")
            self.original_height = self.height()

        if checked:
            self.shrink_btn.setText("🔽 恢复大小")
            self.setWindowTitle("🔽 " + self.base_title + " (已挂载)")
            self.scroll_area.hide()
            self.setMinimumHeight(0)
            self.resize(self.width(), self.original_height // 3)
        else:
            self.shrink_btn.setText("缩小挂载")
            self.setWindowTitle(self.base_title)
            self.scroll_area.show()
            self.resize(self.width(), self.original_height)

    def closeEvent(self, event):
        history_dict = getattr(self.main_app, 'folder_combo_list_history', {})
        history_dict[self.folder_path] = {
            'combo_text': self.combo_box.currentText(),
            'is_compat': self.compat_cb.isChecked(),
            'combos': self.current_combos
        }
        self.main_app.folder_combo_list_history = history_dict
        
        self.main_app.save_combo_list_history_to_db(self.folder_path)
        
        super().closeEvent(event)

    def get_lora_sort_key(self):
        folder = self.main_app.current_folder
        lora_mtimes = {}
        states = self.main_app.folder_states.get(folder, {})
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        
        if folder and os.path.exists(folder):
            files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
            for f in files:
                if states.get(f, 0) == -1: continue
                path = os.path.join(folder, f)
                mtime = os.path.getmtime(path)
                for n, w in self.main_app._get_image_loras(path):
                    if n not in lora_mtimes or mtime > lora_mtimes[n]:
                        lora_mtimes[n] = mtime
                        
        sorted_loras = sorted(lora_mtimes.keys(), key=lambda x: lora_mtimes[x])
        
        custom_order = self.main_app.get_folder_lora_order(folder)
        if custom_order:
            order_dict = {name: i for i, name in enumerate(custom_order)}
            sorted_loras.sort(key=lambda x: order_dict.get(x, 999999))
            
        final_order_dict = {name: i for i, name in enumerate(sorted_loras)}
        
        def sort_key(lora_name):
            return final_order_dict.get(lora_name, 999999)
            
        return sort_key

    def generate_list(self):
        folder = self.main_app.current_folder
        if not folder or not os.path.exists(folder):
            QMessageBox.warning(self, "提示", "请先在主界面选择一个有效的文件夹！")
            return
            
        self.folder_path = folder                                        

        target_len = int(self.combo_box.currentText())
        is_compat = self.compat_cb.isChecked()

        states = self.main_app.folder_states.get(folder, {})
        green_files = [f for f, s in states.items() if s > 0]                  

        sort_key = self.get_lora_sort_key()
        combos_by_len = {}

        for f in green_files:
            path = os.path.join(folder, f)
            if not os.path.exists(path): continue
            
            loras = [n for n, w in self.main_app._get_image_loras(path)]
            unique_loras = list(set(loras))
            if len(unique_loras) < 2: continue 
            
            unique_loras.sort(key=sort_key)
            l = len(unique_loras)
            
            if is_compat:
                if l > target_len: continue
            else:
                if l != target_len: continue
                
            if l not in combos_by_len:
                combos_by_len[l] = set()
            combos_by_len[l].add(tuple(unique_loras))

        self.current_combos = {k: list(v) for k, v in combos_by_len.items()}
        self.render_combos()

    def render_combos(self):
        self.target_scroll_widget = None                            
        
        while self.scroll_layout.count():
            child = self.scroll_layout.takeAt(0)
            w = child.widget()                                           
            if w:
                w.hide()          
                w.setParent(None) 
                w.deleteLater()
        
        if not self.current_combos:
            lbl = QLabel("当前没有符合条件的组合！\n\n(请确保当前文件夹中有【绿标评分】图片，且图片配方中包含足够数量的 Lora)")
            lbl.setStyleSheet("color: #888; font-size: 14px; margin: 20px;")
            self.scroll_layout.addWidget(lbl)
            return

        sort_key = self.get_lora_sort_key()

        for length in sorted(self.current_combos.keys()):
            group_box = QGroupBox(f"--- {length} 个一组 ---")
            group_box.setStyleSheet("""
                QGroupBox { font-weight: bold; color: #E91E63; border: 1px solid #555; border-radius: 6px; margin-top: 15px; padding-top: 15px; font-size: 15px;}
                QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
            """)
            vbox = QVBoxLayout()
            
            sorted_combos = sorted(self.current_combos[length], key=lambda combo: tuple(sort_key(lora) for lora in combo))
            
            for combo_idx, combo in enumerate(sorted_combos):
                row_w = QWidget()
                row_l = QHBoxLayout(row_w)
                row_l.setAlignment(Qt.AlignmentFlag.AlignLeft)
                
                for idx, lora in enumerate(combo):
                    item_w = QWidget()
                    item_l = QVBoxLayout(item_w)
                    item_l.setContentsMargins(0,0,0,0)
                    
                    img_lbl = QLabel()
                    img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    
                    base_pix = QPixmap(80, 80)
                    base_pix.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(base_pix)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    
                    thumb = self.main_app.get_lora_thumb_from_db(lora)
                    if thumb and os.path.exists(thumb):
                        src_pix = QPixmap(thumb).scaled(80, 80, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                        x = (80 - src_pix.width()) // 2
                        y = (80 - src_pix.height()) // 2
                        painter.drawPixmap(x, y, src_pix)
                    else:
                        painter.setFont(QFont("Segoe UI Emoji", 30))
                        painter.setPen(QColor("#9E9E9E"))
                        painter.drawText(base_pix.rect(), Qt.AlignmentFlag.AlignCenter, "📦")
                    painter.end()
                    
                    img_lbl.setPixmap(base_pix)
                    img_lbl.setStyleSheet("border: 1px solid #757575; border-radius: 4px; background-color: #2D2D2D;")
                        
                    txt_lbl = QLabel(lora)
                    txt_lbl.setWordWrap(True)
                    txt_lbl.setFixedWidth(80)
                    txt_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    txt_lbl.setStyleSheet("font-size: 11px; margin-top: 5px;")
                    
                    item_l.addWidget(img_lbl)
                    item_l.addWidget(txt_lbl)
                    row_l.addWidget(item_w)
                    
                    if idx < len(combo) - 1:
                        plus_lbl = QLabel("➕")
                        plus_lbl.setStyleSheet("font-size: 20px; color: #4CAF50; margin: 0 10px;")
                        row_l.addWidget(plus_lbl)
                        
                row_l.addStretch()                         
                
                active_combo = self.main_app.folder_active_combos.get(self.main_app.current_folder)
                is_active = (active_combo and tuple(combo) == active_combo)
                
                set_active_btn = QPushButton("⭐ 当前组合" if is_active else "设为当前")
                if is_active:
                    set_active_btn.setStyleSheet("""
                        QPushButton { background-color: #E91E63; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; border: 2px solid #F8BBD0; }
                    """)
                    self.target_scroll_widget = row_w                                  
                else:
                    set_active_btn.setStyleSheet("""
                        QPushButton { background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
                        QPushButton:hover { background-color: #616161; }
                    """)
                set_active_btn.clicked.connect(lambda checked, c=combo: self.set_active_combo(c))
                row_l.addWidget(set_active_btn)

                import_btn = QPushButton("导入“尝试录入”")
                import_btn.setStyleSheet("""
                    QPushButton { background-color: #FF9800; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
                    QPushButton:hover { background-color: #F57C00; }
                """)
                import_btn.clicked.connect(lambda checked, c=combo: self.import_to_combo_center(c))
                row_l.addWidget(import_btn)
                
                sync_search_btn = QPushButton("同步到检索窗")
                sync_search_btn.setStyleSheet("""
                    QPushButton { background-color: #9C27B0; color: white; font-weight: bold; border-radius: 4px; padding: 6px 15px; }
                    QPushButton:hover { background-color: #7B1FA2; }
                """)
                sync_search_btn.clicked.connect(lambda checked, c=combo: self.sync_to_search(c))
                row_l.addWidget(sync_search_btn)
                        
                vbox.addWidget(row_w)
                
                if combo_idx < len(sorted_combos) - 1:
                    line = QFrame()
                    line.setFrameShape(QFrame.Shape.HLine)
                    line.setStyleSheet("color: #333333; margin: 10px 0;")
                    vbox.addWidget(line)
                
            group_box.setLayout(vbox)
            self.scroll_layout.addWidget(group_box)

        if getattr(self, 'target_scroll_widget', None):
            QTimer.singleShot(50, self.scroll_to_active_widget)

    def set_active_combo(self, combo):
        if not self.main_app.current_folder: return
        self.main_app.folder_active_combos[self.main_app.current_folder] = tuple(combo)
        
        self.main_app.save_active_combo_to_db(self.main_app.current_folder)
        
        self.render_combos() 
        
    def scroll_to_active_widget(self):
        if not hasattr(self, 'target_scroll_widget') or not self.target_scroll_widget: 
            return
        try:
            global_pos = self.target_scroll_widget.mapToGlobal(QPoint(0, 0))
            local_pos = self.scroll_widget.mapFromGlobal(global_pos)
            target_y = local_pos.y()
            
            viewport_height = self.scroll_area.viewport().height()
            center_y = target_y - viewport_height // 2 + self.target_scroll_widget.height() // 2
            
            vbar = self.scroll_area.verticalScrollBar()
            vbar.setValue(int(center_y))
        except Exception as e:
            pass

    def save_list(self):
        if not self.current_combos:
            QMessageBox.warning(self, "提示", "当前没有可保存的组合！")
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存组合列表", "", "JSON Files (*.json)")
        if path:
            try:
                sort_key = self.get_lora_sort_key()
                sorted_export_data = {}
                
                # 获取当前文件夹的精准图参数配置
                folder = self.main_app.current_folder
                precise_files = getattr(self.main_app, 'precise_images', {}).get(folder, set())
                combo_to_precise_params = {}
                for f in precise_files:
                    f_path = os.path.join(folder, f)
                    if os.path.exists(f_path):
                        loras = self.main_app._get_image_loras(f_path)
                        combo_key = tuple(sorted([n for n, w in loras], key=sort_key))
                        params = {n: w for n, w in loras}
                        combo_to_precise_params[combo_key] = params

                for length in sorted(self.current_combos.keys()):
                    sorted_combos = sorted(self.current_combos[length], key=lambda combo: tuple(sort_key(lora) for lora in combo))
                    
                    export_list = []
                    for combo in sorted_combos:
                        combo_key = tuple(sorted(combo, key=sort_key))
                        # 留意该lora组合是否有被设置为精准图的，如果有则同样记录对应lora的参数
                        if combo_key in combo_to_precise_params:
                            export_list.append({
                                "loras": list(combo),
                                "params": combo_to_precise_params[combo_key]
                            })
                        else:
                            # 没有设置精准图则只用记录该lora组合
                            export_list.append(list(combo))
                            
                    sorted_export_data[str(length)] = export_list

                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(sorted_export_data, f, ensure_ascii=False, indent=4)
                QMessageBox.information(self, "成功", "组合列表保存成功！\n此 JSON 文件可以永久保留该筛选记录。")
            except Exception as e:
                QMessageBox.warning(self, "错误", f"保存失败: {e}")

    def load_list(self):
        path, _ = QFileDialog.getOpenFileName(self, "读取组合列表", "", "JSON Files (*.json)")
        if path:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.current_combos = {}
                # 兼容读取带参数的字典格式或原有的列表格式
                for k, v in data.items():
                    combo_list = []
                    for item in v:
                        if isinstance(item, dict) and "loras" in item:
                            combo_list.append(tuple(item["loras"]))
                        else:
                            combo_list.append(tuple(item))
                    self.current_combos[int(k)] = combo_list
                self.render_combos()
                QMessageBox.information(self, "成功", "组合列表读取成功！")
            except Exception as e:
                QMessageBox.warning(self, "错误", f"读取失败: {e}")

    def import_to_combo_center(self, combo):
        if not hasattr(self.main_app, 'lora_combo_win') or not self.main_app.lora_combo_win.isVisible():
            self.main_app.lora_combo_win = LoraCombinationDialog(self.main_app, None)
            self.main_app.lora_combo_win.setModal(False)
            self.main_app.lora_combo_win.setWindowFlags(self.main_app.lora_combo_win.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
            self.main_app.lora_combo_win.show()
        else:
            self.main_app.lora_combo_win.raise_()
            self.main_app.lora_combo_win.activateWindow()

        combo_win = self.main_app.lora_combo_win
        
        for i in range(7):
            if i < len(combo):
                lora_name = combo[i]
                thumb = self.main_app.get_lora_thumb_from_db(lora_name) if lora_name and lora_name != "X" else None
                combo_win.input_slots[i].set_lora(lora_name, thumb)
            else:
                combo_win.input_slots[i].set_lora(None)
                
        QMessageBox.information(self, "导入成功", "已将该 Lora 组合装填进【尝试录入】槽位！\n您可以前往对抗中心微调或直接发起对抗。")

    def sync_to_search(self, combo):
        was_open = hasattr(self.main_app, 'lora_search_win') and self.main_app.lora_search_win.isVisible()
        
        if not was_open:
            self.main_app.open_search_dialog()
            
        if not hasattr(self.main_app, 'lora_search_win') or not self.main_app.lora_search_win.isVisible():
            return
            
        search_win = self.main_app.lora_search_win
        
        for i in range(6):
            combo_box, line_edit = search_win.rows[i]
            if i < len(combo):
                lora_name = combo[i]
                if not lora_name:
                    combo_box.setCurrentText("") 
                elif lora_name == "X":
                    combo_box.setCurrentText("X") 
                else:
                    combo_box.setCurrentText(lora_name) 
            else:
                combo_box.setCurrentText("")           
                
        search_win.raise_()
        search_win.activateWindow()
        
        if not was_open:
            combo_rect = self.geometry()
            new_x = combo_rect.right() + 20
            new_y = combo_rect.top()
            search_win.move(new_x, new_y)
            
        QMessageBox.information(self, "同步完成", "已将该组合自动同步至检索面板！\n您现在可以直接点击紫色的【计算并在图库中标记】按钮。")




class ToolboxDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("工具箱")
        self.setFixedSize(320, 350)                             
        layout = QVBoxLayout(self)
        
        self.del_dup_btn = QPushButton("删除重复图片 (智能识别名)")
        self.del_dup_btn.setStyleSheet("""
            QPushButton {
                background-color: #F44336; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 10px;
                font-size: 14px;
            }
            QPushButton:hover { background-color: #D32F2F; }
        """)
        self.del_dup_btn.clicked.connect(self.delete_duplicates)
        layout.addWidget(self.del_dup_btn)
        
        self.lora_combo_btn = QPushButton("Lora 组合对抗记录")
        self.lora_combo_btn.setStyleSheet("""
            QPushButton {
                background-color: #9C27B0; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 10px;
                font-size: 14px;
                margin-top: 10px;
            }
            QPushButton:hover { background-color: #7B1FA2; }
        """)
        self.lora_combo_btn.clicked.connect(self.open_lora_combination)
        layout.addWidget(self.lora_combo_btn)

        self.combo_list_btn = QPushButton("组合列表 (提纯绿标数据)")
        self.combo_list_btn.setStyleSheet("""
            QPushButton {
                background-color: #00BCD4; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 10px;
                font-size: 14px;
                margin-top: 10px;
            }
            QPushButton:hover { background-color: #0097A7; }
        """)
        self.combo_list_btn.clicked.connect(self.open_combo_list)
        layout.addWidget(self.combo_list_btn)
        
        speed_group = QGroupBox("图库滚动条速度")
        speed_group.setStyleSheet("""
            QGroupBox { font-weight: bold; color: #4CAF50; border: 1px solid #757575; border-radius: 6px; margin-top: 15px; padding-top: 15px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
        """)
        speed_layout = QHBoxLayout(speed_group)
        
        self.scroll_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.scroll_speed_slider.setRange(10, 200)             
        current_speed = int(float(self.main_app.settings.value("scroll_speed_multiplier", 0.5)) * 100)
        self.scroll_speed_slider.setValue(current_speed)
        
        self.scroll_speed_label = QLabel(f"{current_speed}%")
        self.scroll_speed_label.setFixedWidth(40)
        self.scroll_speed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.scroll_speed_slider.valueChanged.connect(self.on_scroll_speed_changed)
        
        speed_layout.addWidget(self.scroll_speed_slider)
        speed_layout.addWidget(self.scroll_speed_label)
        layout.addWidget(speed_group)
        
        layout.addStretch()

    def on_scroll_speed_changed(self, value):
        self.scroll_speed_label.setText(f"{value}%")
        self.main_app.settings.setValue("scroll_speed_multiplier", value / 100.0)

    def open_lora_combination(self):
        if not self.main_app.current_folder or not os.path.exists(self.main_app.current_folder):
            QMessageBox.warning(self, "提示", "请先在主界面左侧选择一个有效的文件夹！")
            return
        
        if hasattr(self.main_app, 'lora_combo_win') and self.main_app.lora_combo_win.isVisible():
            self.main_app.lora_combo_win.raise_()
            self.main_app.lora_combo_win.activateWindow()
            return
            
        self.main_app.lora_combo_win = LoraCombinationDialog(self.main_app, None)
        self.main_app.lora_combo_win.setModal(False)
        self.main_app.lora_combo_win.setWindowFlags(self.main_app.lora_combo_win.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.main_app.lora_combo_win.show()

    def open_combo_list(self):
        if not self.main_app.current_folder or not os.path.exists(self.main_app.current_folder):
            QMessageBox.warning(self, "提示", "请先在主界面左侧选择一个有效的文件夹！")
            return
            
        if hasattr(self.main_app, 'combo_list_win') and self.main_app.combo_list_win.isVisible():
            self.main_app.combo_list_win.raise_()
            self.main_app.combo_list_win.activateWindow()
            return
            
        self.main_app.combo_list_win = ComboListDialog(self.main_app, None)
        self.main_app.combo_list_win.show()

    def delete_duplicates(self):
        folder = self.main_app.current_folder
        if not folder or not os.path.exists(folder):
            QMessageBox.warning(self, "错误", "请先选择一个有效的文件夹！")
            return
            
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
        files = set([f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts])
        
        duplicates = []
        for f in files:
            match = re.search(r'^(.*?)(?:\s*\(\d+\))+(\.[a-zA-Z0-9]+)$', f)
            if match:
                original = match.group(1) + match.group(2)
                if original in files:
                    duplicates.append(f)
                    
        if not duplicates:
            QMessageBox.information(self, "检测结果", "当前文件夹未检测到（带(1)、(2)后缀等）的重复图片。")
            return
            
        display_list = "\n".join(duplicates[:10])
        if len(duplicates) > 10:
            display_list += f"\n...等共 {len(duplicates)} 个文件"
            
        reply = QMessageBox.question(self, "发现重复图片", 
                                     f"检测到以下从属的重复图片：\n\n{display_list}\n\n是否确认从本地永久删除它们？",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                                     
        if reply == QMessageBox.StandardButton.Yes:
            deleted_count = 0
            for f in duplicates:
                path = os.path.join(folder, f)
                try:
                    os.remove(path)
                    deleted_count += 1
                    self.main_app.remove_file_from_db_records(folder, f)
                except Exception as e:
                    print(f"删除失败: {f}, {e}")
                    
            QMessageBox.information(self, "清理完成", f"成功物理删除了 {deleted_count} 张重复图片！")
            self.main_app.load_images(folder)           

class NodePreviewDialog(QDialog):
    def __init__(self, start_idx, nodes_data, parent=None):
        super().__init__(parent)
        self.nodes_data = nodes_data
        self.current_idx = start_idx
        self.setWindowTitle("大图预览 - 节点穿梭推演 (←左键 | 右键→)")
        self.resize(1000, 900)
        
        
        
        self.setModal(False)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        
        self.img_lbl = QLabel()
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_lbl.setStyleSheet("background-color: #111;")
        self.img_lbl.setMinimumSize(1, 1)                                              
        
        self.img_lbl.installEventFilter(self)
        self.img_lbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.img_lbl.customContextMenuRequested.connect(self.show_image_context_menu)
        
        self.layout.addWidget(self.img_lbl, stretch=1)
        
        self.info_lbl = QLabel()
        self.info_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #FFF; background-color: #E91E63; padding: 12px;")
        self.info_lbl.setWordWrap(True)
        self.layout.addWidget(self.info_lbl)
        
        self.current_pixmap = None
        self.update_display()
        
    def update_data(self, start_idx, nodes_data):
        self.nodes_data = nodes_data
        self.current_idx = start_idx
        self.update_display()
        
    def update_display(self):
        data = self.nodes_data[self.current_idx]
        path = data["path"]
        title = data["title"]
        loras = data["loras"]
        prev_loras_dict = data.get("prev_loras_dict", {})
        node_index = data.get("node_index", 0)
        
        lora_strs = []
        for n, w in loras:
            is_changed = False
            if node_index > 0:
                prev_w = prev_loras_dict.get(str(n), None)
                try:
                    is_changed = float(w) != float(prev_w)
                except:
                    is_changed = str(w).strip() != str(prev_w).strip() if prev_w is not None else True
            
            if is_changed:
                lora_strs.append(f"<span style='color: #FF9800; font-size: 18px; text-shadow: 1px 1px 2px black;'>✨ <b>{n}: {w}</b></span>")
            else:
                lora_strs.append(f"{n}: {w}")
                
        lora_str = "&nbsp;&nbsp;|&nbsp;&nbsp;".join(lora_strs)
        
        is_excluded = data.get("is_excluded", False)
        if is_excluded:
            self.info_lbl.setText(f"【{title}】 <span style='color:#F44336;'>(🚫 已排除)</span> 配方: {lora_str}<br>(← 左键上一张 | 右键下一张 →)")
        else:
            self.info_lbl.setText(f"【{title}】 配方: {lora_str}<br>(← 左键上一张 | 右键下一张 →)")
        
        if path and os.path.exists(path):
            self.current_pixmap = QPixmap(path)
        else:
            self.current_pixmap = None
            
        self.refresh_image()

    def refresh_image(self):
        if self.current_pixmap and not self.current_pixmap.isNull():
            scaled = self.current_pixmap.scaled(self.img_lbl.width(), self.img_lbl.height(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.img_lbl.setPixmap(scaled)
            self.img_lbl.setStyleSheet("background-color: #111;")
        else:
            self.img_lbl.clear()
            self.img_lbl.setText("该推演节点暂无匹配的渲染图")
            self.img_lbl.setStyleSheet("background-color: #111; color: #888; font-size: 24px;")
            
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Left:
            self.step_preview(-1)
        elif event.key() == Qt.Key.Key_Right:
            self.step_preview(1)
        else:
            super().keyPressEvent(event)
            
    def step_preview(self, step):
        if not self.nodes_data: return
        n = len(self.nodes_data)
        
        for _ in range(n):
            self.current_idx = (self.current_idx + step) % n
            if not self.nodes_data[self.current_idx].get("is_excluded", False):
                break
        self.update_display()
            
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_image()

    def show_image_context_menu(self, pos):
        if not self.nodes_data or self.current_idx < 0 or self.current_idx >= len(self.nodes_data): return
        data = self.nodes_data[self.current_idx]
        w = data.get("widget")                    
        if not w: return
        
        menu = QMenu(self)
        is_ex = getattr(w, 'is_excluded', False)
        action_text = "✅ 恢复图片预览" if is_ex else "❌ 排除图片 (大图预览时跳过)"
        exclude_action = menu.addAction(action_text)
        action = menu.exec(self.img_lbl.mapToGlobal(pos))
        
        if action == exclude_action:
            w.is_excluded = not is_ex
            w.refresh_image_display()                       
            data["is_excluded"] = w.is_excluded                 
            self.update_display()                         
            
    def eventFilter(self, obj, event):
        if obj == self.img_lbl and event.type() == QEvent.Type.MouseButtonDblClick:
            if event.button() == Qt.MouseButton.LeftButton:
                if self.isMaximized():
                    self.img_lbl.clear() 
                    
                    self.showNormal()
                    if hasattr(self, 'normal_geometry') and self.normal_geometry:
                        self.setGeometry(self.normal_geometry)
                else:
                    self.normal_geometry = self.geometry()
                    self.showMaximized()
                return True
        return super().eventFilter(obj, event)


class LoraLockSettingsDialog(QDialog):
    def __init__(self, locked_params, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ Lora 参数锁定设置")
        self.resize(450, 400)
        self.locked_params = locked_params            
        
        layout = QVBoxLayout(self)
        
        tip = QLabel("开启右侧锁头后，在【锁定数值】模式下查询时，\n系统将只显示该 Lora 严格等于设定权重的衍生节点。")
        tip.setStyleSheet("color: #FF9800; font-weight: bold; margin-bottom: 10px;")
        layout.addWidget(tip)
        
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        self.vbox = QVBoxLayout(content)
        
        self.row_widgets = []
        for lora_name, data in self.locked_params.items():
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 5, 0, 5)
            
            name_lbl = QLabel(lora_name)
            name_lbl.setFixedWidth(180)
            name_lbl.setWordWrap(True)
            name_lbl.setStyleSheet("font-weight: bold;")
            
            weight_edit = QLineEdit(str(data["weight"]))
            weight_edit.setFixedWidth(80)
            
            lock_btn = QPushButton("🔒 已锁定" if data["is_locked"] else "🔓 未锁定")
            lock_btn.setCheckable(True)
            lock_btn.setChecked(data["is_locked"])
            self.update_btn_style(lock_btn, data["is_locked"])
            
            lock_btn.clicked.connect(lambda checked, b=lock_btn: self.update_btn_style(b, checked))
            
            row_layout.addWidget(name_lbl)
            row_layout.addWidget(weight_edit)
            row_layout.addWidget(lock_btn)
            row_layout.addStretch()
            
            self.vbox.addWidget(row)
            self.row_widgets.append((lora_name, weight_edit, lock_btn))
            
        self.vbox.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)
        
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def update_btn_style(self, btn, is_locked):
        if is_locked:
            btn.setText("🔒 已锁定")
            btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; border-radius: 4px; padding: 4px 8px;")
        else:
            btn.setText("🔓 未锁定")
            btn.setStyleSheet("background-color: #757575; color: white; border-radius: 4px; padding: 4px 8px;")

    def get_result(self):
        result = {}
        for name, edit, btn in self.row_widgets:
            result[name] = {
                "weight": edit.text().strip(),
                "is_locked": btn.isChecked()
            }
        return result

class LoraColumnWidget(QGroupBox):
    confirmClicked = pyqtSignal(list, list)                                
    deleteClicked = pyqtSignal(QWidget) 
    
    def __init__(self, main_app, loras, node_index=0, prev_loras=None, parent=None):
        super().__init__("创世节点 (原图)" if node_index == 0 else f"衍生推演节点 {node_index}", parent)
        self.main_app = main_app
        self.loras = [[l[0], l[1], l[1]] for l in loras] 
        self.node_index = node_index
        self.prev_loras_dict = {str(n): str(w) for n, w in prev_loras} if prev_loras else {}
        
        self.setFixedWidth(280)                           
        
        self.setStyleSheet("""
            QGroupBox { font-weight: bold; color: #E91E63; border: 2px solid #555; border-radius: 6px; margin-top: 10px; padding-top: 15px;}
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
        """)
        
        self.layout = QVBoxLayout(self)
        
        self.list_widget = QListWidget()
        self.list_widget.setIconSize(QSize(60, 60))
        self.list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)                    
        self.list_widget.setStyleSheet("""
            QListWidget::item { padding: 5px; border-bottom: 1px solid #444; }
            QListWidget::item:hover { background-color: rgba(233, 30, 99, 0.2); border: 1px solid #E91E63; }
            QListWidget::item:selected { background-color: #9C27B0; color: white; border: 2px solid #E91E63; }
        """)
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)
        self.layout.addWidget(self.list_widget)
        
        self.refresh_list()
        
        btn_layout = QVBoxLayout()
        row_btn_layout = QHBoxLayout()
        
        self.update_btn = QPushButton("只更新此推演")
        self.update_btn.setStyleSheet("background-color: #2196F3; color: white; font-weight: bold; padding: 8px; border-radius: 4px;")
        self.update_btn.clicked.connect(self.on_update_this)
        row_btn_layout.addWidget(self.update_btn)
        
        self.confirm_btn = QPushButton("衍生下一步 ➡️")
        self.confirm_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; padding: 8px; border-radius: 4px;")
        self.confirm_btn.clicked.connect(self.on_confirm)
        row_btn_layout.addWidget(self.confirm_btn)
        
        btn_layout.addLayout(row_btn_layout)
        
        self.refresh_btn = QPushButton("🔄 刷新匹配图片")
        self.refresh_btn.setStyleSheet("background-color: #9C27B0; color: white; font-weight: bold; padding: 8px; border-radius: 4px; margin-top: 5px;")
        self.refresh_btn.clicked.connect(self.on_refresh_clicked)
        btn_layout.addWidget(self.refresh_btn)
        
        if self.node_index > 0:
            self.delete_btn = QPushButton("❌ 删除此推演节点")
            self.delete_btn.setStyleSheet("background-color: #F44336; color: white; font-weight: bold; padding: 8px; border-radius: 4px; margin-top: 5px;")
            self.delete_btn.clicked.connect(self.on_delete)
            btn_layout.addWidget(self.delete_btn)
            
        self.layout.addLayout(btn_layout)
        
        self.img_label = QLabel("寻找匹配图片中...")
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setFixedSize(250, 250)
        self.img_label.setStyleSheet("border: 1px dashed #888; background-color: #222; margin-top: 10px;")
        self.layout.addWidget(self.img_label)
        
        self.matched_image_path = None
        self.is_excluded = False                     
        
        self.img_label.installEventFilter(self)
        
        self.img_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.img_label.customContextMenuRequested.connect(self.show_image_context_menu)
        
        QTimer.singleShot(100, self.find_matching_image)
        
        self.drag_start_pos = None                           

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return super().mouseMoveEvent(event)
        if getattr(self, 'drag_start_pos', None) is None or (event.pos() - self.drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            return super().mouseMoveEvent(event)

        from PyQt6.QtCore import QMimeData
        drag = QDrag(self)
        mime_data = QMimeData()
        
        idx = -1
        parent_layout = self.parentWidget().layout()
        if parent_layout:
            for i in range(parent_layout.count()):
                if parent_layout.itemAt(i).widget() == self:
                    idx = i
                    break
                    
        mime_data.setData('application/x-node-index', str(idx).encode('utf-8'))
        drag.setMimeData(mime_data)
        
        pixmap = self.grab()
        drag.setPixmap(pixmap)
        drag.setHotSpot(event.pos())
        
        drag.exec(Qt.DropAction.MoveAction)
        self.drag_start_pos = None
        super().mouseMoveEvent(event)

    def _is_diff(self, w1, w2):
        try: return float(w1) != float(w2)
        except: return str(w1).strip() != str(w2).strip()
        
    def refresh_list(self):
        self.list_widget.clear()
        for name, base_w, target_w in self.loras:
            is_changed_from_prev = False
            if self.node_index > 0:
                prev_w = self.prev_loras_dict.get(str(name), None)
                if prev_w is None or self._is_diff(prev_w, base_w):
                    is_changed_from_prev = True
                    
            is_pending = self._is_diff(base_w, target_w)
            
            if is_pending:
                weight_str = f"{base_w}  ➡️  {target_w}"
            else:
                weight_str = f"{base_w}"
                
            lock_icon = ""
            main_win = self.window()
            if (hasattr(main_win, 'lock_values_btn') and main_win.lock_values_btn.isChecked() and
                hasattr(main_win, 'filter_btn') and main_win.filter_btn.isChecked()):
                if hasattr(main_win, 'locked_lora_params') and main_win.locked_lora_params.get(name, {}).get("is_locked", False):
                    lock_icon = "  🟢🔒"

            display_text = f"✨ [推演变动] {name}{lock_icon}\n权重: {weight_str}" if is_changed_from_prev else f"{name}{lock_icon}\n权重: {weight_str}"
            
            item = QListWidgetItem(display_text)
            item.setData(Qt.ItemDataRole.UserRole, (name, base_w, target_w))
            
            if is_pending:
                item.setBackground(QBrush(QColor(33, 150, 243, 40)))         
                item.setForeground(QBrush(QColor("#64B5F6")))
            elif is_changed_from_prev:
                item.setBackground(QBrush(QColor(255, 87, 34, 80)))            
                item.setForeground(QBrush(QColor("#FF9800")))                         
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            
            thumb_path = self.main_app.get_lora_thumb_from_db(name)
            base_pix = QPixmap(60, 60)
            base_pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(base_pix)
            if thumb_path and os.path.exists(thumb_path):
                pix = QPixmap(thumb_path).scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                x = (60 - pix.width()) // 2
                y = (60 - pix.height()) // 2
                painter.drawPixmap(x, y, pix)
            else:
                painter.setFont(QFont("Segoe UI Emoji", 30))
                painter.setPen(QColor("#9E9E9E"))
                painter.drawText(base_pix.rect(), Qt.AlignmentFlag.AlignCenter, "📦")
            painter.end()
            item.setIcon(QIcon(base_pix))
            
            self.list_widget.addItem(item)
            
        self.list_widget.doItemsLayout()                     
        total_height = 0
        
        for i in range(self.list_widget.count()):
            rect = self.list_widget.visualItemRect(self.list_widget.item(i))
            total_height += rect.height()
            
        if total_height == 0:
            for i in range(self.list_widget.count()):
                total_height += self.list_widget.sizeHintForRow(i)
                
        if self.list_widget.count() > 0:
            self.list_widget.setFixedHeight(total_height + self.list_widget.frameWidth() * 2 + 5)
        else:
            self.list_widget.setFixedHeight(0)              
            
    def on_item_double_clicked(self, item):
        name, base_w, target_w = item.data(Qt.ItemDataRole.UserRole)
        idx = self.list_widget.row(item)
        
        text, ok = QInputDialog.getText(self, "修改 Lora 权重参数", f"直接修改 [{name}] 的权重参数：", text=str(target_w))
        if ok and text and text.strip():
            new_weight = text.strip()
            self.loras[idx][2] = new_weight                        
            self.refresh_list()
            
            main_win = self.window()
            if hasattr(main_win, 'update_unchanged_area'):
                main_win.update_unchanged_area()

    def on_update_this(self):
        for l in self.loras:
            l[1] = l[2] 
        self.refresh_list()
        self.find_matching_image()
        
        main_win = self.window()
        if hasattr(main_win, 'update_unchanged_area'):
            main_win.update_unchanged_area()

    def on_confirm(self):
        next_loras = [[l[0], l[2]] for l in self.loras]
        
        current_base_loras = [[l[0], l[1]] for l in self.loras]
        
        for l in self.loras:
            l[2] = l[1] 
        self.refresh_list()
        
        self.confirmClicked.emit(next_loras, current_base_loras)
        
    def on_delete(self):
        reply = QMessageBox.question(self, "确认删除", "确定要删除此推演节点吗？(右侧节点编号将自动前移重组)", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.deleteClicked.emit(self)
            
    def on_refresh_clicked(self):
        self.find_matching_image()
        
        main_win = self.window()
        if hasattr(main_win, 'update_preview_if_open'):
            main_win.update_preview_if_open()
        
    def find_matching_image(self):
        self.img_label.clear()
        self.img_label.setText("寻找匹配图片中...")
        QApplication.processEvents()
        
        folder = self.main_app.current_folder
        if not folder or not os.path.exists(folder):
            self.matched_image_path = None
            self.refresh_image_display()
            return
            
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        def normalize_lora(n, w):
            try: return (n, f"{float(w):.2f}")
            except: return (n, str(w))
            
        target_set = set([normalize_lora(n, b_w) for n, b_w, t_w in self.loras])
        
        match_found = False
        for f in files:
            path = os.path.join(folder, f)
            img_loras = self.main_app._get_image_loras(path)
            img_set = set([normalize_lora(n, w) for n, w in img_loras])
            
            if img_set == target_set:
                self.matched_image_path = path
                match_found = True
                break
                
        if not match_found:
            self.matched_image_path = None
            
        self.refresh_image_display()

    def refresh_image_display(self):
        if getattr(self, 'matched_image_path', None) and os.path.exists(self.matched_image_path):
            pix = QPixmap(self.matched_image_path)
            if not pix.isNull():
                scaled = pix.scaled(250, 250, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                
                if getattr(self, 'is_excluded', False):
                    painter = QPainter(scaled)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawRect(0, 0, scaled.width(), scaled.height())
                    
                    pen = QPen(QColor("#F44336"), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen)
                    cx, cy = scaled.width() // 2, scaled.height() // 2
                    size = 40
                    painter.drawLine(cx - size, cy - size, cx + size, cy + size)
                    painter.drawLine(cx + size, cy - size, cx - size, cy + size)
                    painter.end()
                    self.img_label.setStyleSheet("border: 3px solid #F44336;")
                else:
                    self.img_label.setStyleSheet("border: 3px solid #4CAF50;")
                    
                self.img_label.setPixmap(scaled)
        else:
            self.img_label.clear()
            self.img_label.setText("未找到匹配该配方的图片")
            self.img_label.setStyleSheet("border: 1px dashed #888; color: #888; margin-top: 10px;")

    def show_image_context_menu(self, pos):
        if not getattr(self, 'matched_image_path', None): return
        menu = QMenu(self)
        action_text = "✅ 恢复图片预览" if getattr(self, 'is_excluded', False) else "❌ 排除图片 (大图预览时跳过)"
        exclude_action = menu.addAction(action_text)
        action = menu.exec(self.img_label.mapToGlobal(pos))
        
        if action == exclude_action:
            self.is_excluded = not getattr(self, 'is_excluded', False)
            self.refresh_image_display()
            
            main_win = self.window()
            if hasattr(main_win, 'update_preview_if_open'):
                main_win.update_preview_if_open()
            
    def eventFilter(self, obj, event):
        if obj == self.img_label:
            main_win = self.window()
            is_preview_open = hasattr(main_win, 'preview_dialog') and main_win.preview_dialog.isVisible()

            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if is_preview_open:
                    if hasattr(main_win, 'open_node_preview'):
                        main_win.open_node_preview(self)
                    return True
                    
            elif event.type() == QEvent.Type.MouseButtonDblClick:
                if not is_preview_open:
                    if hasattr(main_win, 'open_node_preview'):
                        main_win.open_node_preview(self)
                    return True
                    
        return super().eventFilter(obj, event)

class DraggableNodeContainer(QWidget):
    nodeMoved = pyqtSignal(int, int)
    nodeSwapped = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.custom_drop_idx = None
        self.custom_swap_widget = None

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat('application/x-node-index'):
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not event.mimeData().hasFormat('application/x-node-index'):
            event.ignore()
            return

        event.accept()
        pos = event.position().toPoint()
        src_idx = int(event.mimeData().data('application/x-node-index').data().decode('utf-8'))
        layout = self.layout()
        
        target_widget = None
        target_idx = layout.count()
        for i in range(layout.count()):
            w = layout.itemAt(i).widget()
            if w and w.geometry().contains(pos):
                target_widget = w
                target_idx = i
                break

        self.custom_drop_idx = None
        self.custom_swap_widget = None

        if target_widget and target_idx != src_idx:
            rect = target_widget.geometry()
            width = rect.width()
            if rect.left() + width * 0.25 < pos.x() < rect.right() - width * 0.25:
                self.custom_swap_widget = target_widget
        
        if not self.custom_swap_widget:
            if target_widget:
                rect = target_widget.geometry()
                if pos.x() > rect.center().x():
                    self.custom_drop_idx = target_idx + 1
                else:
                    self.custom_drop_idx = target_idx
            else:
                self.custom_drop_idx = layout.count()

        self.update()

    def dragLeaveEvent(self, event):
        self.custom_drop_idx = None
        self.custom_swap_widget = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasFormat('application/x-node-index'):
            event.ignore()
            return

        src_idx = int(event.mimeData().data('application/x-node-index').data().decode('utf-8'))
        
        if self.custom_swap_widget is not None:
            layout = self.layout()
            target_idx = -1
            for i in range(layout.count()):
                if layout.itemAt(i).widget() == self.custom_swap_widget:
                    target_idx = i
                    break
                    
            self.custom_drop_idx = None
            self.custom_swap_widget = None
            self.update()
            event.ignore()
            if target_idx != -1:
                self.nodeSwapped.emit(src_idx, target_idx)
            return
            
        if self.custom_drop_idx is not None:
            drop_idx = self.custom_drop_idx
            self.custom_drop_idx = None
            self.update()
            event.ignore()
            if drop_idx > src_idx:
                drop_idx -= 1
            if drop_idx != src_idx:
                self.nodeMoved.emit(src_idx, drop_idx)
            return
            
        self.custom_drop_idx = None
        self.custom_swap_widget = None
        self.update()
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        if self.custom_swap_widget is not None:
            rect = self.custom_swap_widget.geometry()
            pen_dash = QPen(QColor("#4CAF50"), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen_dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            
            cx, cy = rect.center().x(), rect.center().y()
            painter.setBrush(QBrush(QColor("#4CAF50")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(cx - 15, cy - 10, 20, 4)
            poly_right = QPolygon([QPoint(cx + 5, cy - 15), QPoint(cx + 5, cy - 5), QPoint(cx + 15, cy - 10)])
            painter.drawPolygon(poly_right)
            painter.drawRect(cx - 5, cy + 6, 20, 4)
            poly_left = QPolygon([QPoint(cx - 5, cy + 1), QPoint(cx - 5, cy + 11), QPoint(cx - 15, cy + 6)])
            painter.drawPolygon(poly_left)
            
        elif self.custom_drop_idx is not None:
            layout = self.layout()
            idx = self.custom_drop_idx
            w_left = layout.itemAt(idx - 1).widget() if idx > 0 else None
            w_right = layout.itemAt(idx).widget() if idx < layout.count() else None
            
            rect_left = w_left.geometry() if w_left else None
            rect_right = w_right.geometry() if w_right else None
            
            spacing = layout.spacing()
            if rect_left and rect_right:
                line_x = (rect_left.right() + rect_right.left()) // 2
                line_y1, line_y2 = min(rect_left.top(), rect_right.top()), max(rect_left.bottom(), rect_right.bottom())
            elif rect_left:
                line_x, line_y1, line_y2 = rect_left.right() + spacing // 2, rect_left.top(), rect_left.bottom()
            elif rect_right:
                line_x, line_y1, line_y2 = rect_right.left() - spacing // 2, rect_right.top(), rect_right.bottom()
            else:
                painter.end()
                return
                
            pen_line = QPen(QColor("#FF9800"), 4, Qt.PenStyle.SolidLine)
            painter.setPen(pen_line)
            painter.drawLine(line_x, line_y1, line_x, line_y2)
            
        painter.end()

class EvolutionLoadDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("读取演化树存档")
        self.resize(800, 500)
        
        layout = QVBoxLayout(self)
        
        tip = QLabel("可添加指定 Lora 进行精确查询，不填则默认显示所有存档：\n(规则：查询结果的 Lora 总数必须与您填写的有效数量完全一致，且包含这些 Lora)")
        tip.setStyleSheet("color: #888; font-weight: bold;")
        layout.addWidget(tip)
        
        slot_layout = QHBoxLayout()
        self.slots = []
        for i in range(6):
            slot = ComboSlotWidget(f"槽位 {i+1}", self)
            slot.doubleClicked.connect(self.on_slot_clicked)
            self.slots.append(slot)
            slot_layout.addWidget(slot)
        layout.addLayout(slot_layout)
        
        btn_layout = QHBoxLayout()
        
        self.clear_btn = QPushButton("🗑️ 清空槽位")
        self.clear_btn.setStyleSheet("background-color: #757575; color: white; font-weight: bold; padding: 10px; border-radius: 4px; font-size: 14px;")
        self.clear_btn.clicked.connect(self.on_clear_slots)
        btn_layout.addWidget(self.clear_btn)
        
        self.search_btn = QPushButton("🔍 查询存档")
        self.search_btn.setStyleSheet("background-color: #9C27B0; color: white; font-weight: bold; padding: 10px; border-radius: 4px; font-size: 14px;")
        self.search_btn.clicked.connect(self.do_search)
        btn_layout.addWidget(self.search_btn)
        
        layout.addLayout(btn_layout)
        
        self.result_list = QListWidget()
        self.result_list.setStyleSheet("QListWidget::item { padding: 10px; border-bottom: 1px solid #444; } QListWidget::item:hover { background-color: rgba(156, 39, 176, 0.2); }")
        self.result_list.itemDoubleClicked.connect(self.on_item_double_clicked)
        
        self.result_list.itemClicked.connect(self.on_item_clicked)
        self.result_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.result_list.customContextMenuRequested.connect(self.show_context_menu)
        
        layout.addWidget(self.result_list)
        
        self.selected_nodes_data = None
        
        self.all_loras = self.get_all_loras()
        
        self.do_search()

    def get_all_loras(self):
        loras = set()
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        folder = self.main_app.current_folder
        if folder and os.path.exists(folder):
            for f in os.listdir(folder):
                if os.path.splitext(f)[1].lower() in valid_exts:
                    path = os.path.join(folder, f)
                    for n, w in self.main_app._get_image_loras(path):
                        loras.add(n)
        return sorted(list(loras))

    def on_slot_clicked(self, slot_widget):
        dialog = LoraSelectionDialog(self.all_loras, self.main_app, set(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            lora = dialog.selected_lora
            thumb = self.main_app.get_lora_thumb_from_db(lora) if lora and lora != "X" else None
            slot_widget.set_lora(lora, thumb)

    def on_clear_slots(self):
        for slot in self.slots:
            slot.set_lora(None)
        self.do_search()              

    def do_search(self):
        self.result_list.clear()
        input_loras = set([s.current_lora for s in self.slots if s.current_lora and s.current_lora != "X"])
        
        if not hasattr(self.main_app, 'db_conn'): return
        cursor = self.main_app.db_conn.cursor()
        cursor.execute('SELECT id, save_time, lora_names, nodes_data FROM evolution_saves WHERE folder_path = ? ORDER BY save_time DESC', (self.main_app.current_folder,))
        
        for row in cursor.fetchall():
            s_id, s_time, l_names, n_data = row
            db_loras = set(l_names.split(",")) if l_names else set()
            
            match = False
            if not input_loras:
                match = True
            else:
                if len(input_loras) == len(db_loras) and input_loras.issubset(db_loras):
                    match = True
                    
            if match:
                nodes_list = json.loads(n_data)
                display_text = f"🕒 [{s_time}]   📦 包含 LoRAs: {l_names}   (共 {len(nodes_list)} 个节点)"
                item = QListWidgetItem(display_text)
                item.setData(Qt.ItemDataRole.UserRole, (s_id, l_names, nodes_list))
                self.result_list.addItem(item)
                
    def on_item_clicked(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data: return
        
        s_id, l_names, nodes_list = data
        loras = [n.strip() for n in l_names.split(",")] if l_names else []
        
        for i, slot in enumerate(self.slots):
            if i < len(loras):
                lora = loras[i]
                thumb = self.main_app.get_lora_thumb_from_db(lora) if lora and lora != "X" else None
                slot.set_lora(lora, thumb)
            else:
                slot.set_lora(None)

    def on_item_double_clicked(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data: return
        self.selected_nodes_data = data[2]
        self.accept()

    def show_context_menu(self, pos):
        item = self.result_list.itemAt(pos)
        if not item: return
        
        menu = QMenu(self)
        delete_action = menu.addAction("❌ 删除该存档")
        
        action = menu.exec(self.result_list.mapToGlobal(pos))
        
        if action == delete_action:
            reply = QMessageBox.question(self, "确认删除", "确定要永久删除此演化树存档吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                data = item.data(Qt.ItemDataRole.UserRole)
                if not data: return
                s_id = data[0]           
                
                cursor = self.main_app.db_conn.cursor()
                cursor.execute('DELETE FROM evolution_saves WHERE id = ?', (s_id,))
                self.main_app.db_conn.commit()
                
                self.do_search()             

class LoraScreenshotWindow(QDialog):
    def __init__(self, main_app, initial_loras, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("Lora 炼丹参数推演分支演化树")
        self.resize(900, 600)
        
        self.setModal(False)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        
        self.layout = QVBoxLayout(self)

        toolbar = QHBoxLayout()
        
        self.save_btn = QPushButton("💾 保存当前演化")
        self.save_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.save_btn.clicked.connect(self.save_evolution)
        toolbar.addWidget(self.save_btn)
        
        self.load_btn = QPushButton("📂 读取")
        self.load_btn.setStyleSheet("background-color: #2196F3; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.load_btn.clicked.connect(self.load_evolution)
        toolbar.addWidget(self.load_btn)
        
        toolbar.addStretch()
        
        self.locked_lora_params = {l[0]: {"weight": str(l[1]), "is_locked": False} for l in initial_loras}

        self.lock_values_btn = QPushButton("锁定数值")
        self.lock_values_btn.setCheckable(True)
        self.lock_values_btn.setStyleSheet("""
            QPushButton:checked { background-color: #E91E63; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px; }
        """)
        self.lock_values_btn.clicked.connect(self.on_lock_values_toggled)
        toolbar.addWidget(self.lock_values_btn)

        self.lock_settings_btn = QPushButton("⚙️")
        self.lock_settings_btn.setStyleSheet("background-color: #555; color: white; font-weight: bold; padding: 6px 10px; border-radius: 4px; font-size: 14px;")
        self.lock_settings_btn.clicked.connect(self.open_lock_settings)
        toolbar.addWidget(self.lock_settings_btn)
        
        toolbar.addSpacing(15)

        self.filter_label = QLabel("单一变量筛选:")              
        toolbar.addWidget(self.filter_label)
        self.filter_combo = QComboBox()
        self.filter_combo.setStyleSheet("padding: 4px; font-weight: bold;")
        for l in initial_loras:
            self.filter_combo.addItem(l[0])
        toolbar.addWidget(self.filter_combo)
        
        self.filter_btn = QPushButton("🔍 查询")
        self.filter_btn.setCheckable(True)
        self.filter_btn.setStyleSheet("""
            QPushButton:checked { background-color: #FF9800; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px; }
        """)
        self.filter_btn.clicked.connect(self.toggle_filter)
        toolbar.addWidget(self.filter_btn)
        
        self.smart_calc_btn = QPushButton("🧠 智能计算")
        self.smart_calc_btn.setStyleSheet("background-color: #00BCD4; color: white; font-weight: bold; padding: 6px 15px; border-radius: 4px;")
        self.smart_calc_btn.clicked.connect(self.smart_calculate)
        toolbar.addWidget(self.smart_calc_btn)
        
        self.layout.addLayout(toolbar)
        self.unchanged_group = QGroupBox("🧊 全局未变动特征 (公共参数)")
        self.unchanged_group.setStyleSheet("""
            QGroupBox { font-weight: bold; color: #4CAF50; border: 1px solid #555; border-radius: 6px; margin-top: 5px; padding-top: 15px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
        """)
        self.unchanged_layout = QHBoxLayout(self.unchanged_group)
        
        
        self.unchanged_label = QLabel("计算中...")
        self.unchanged_label.setWordWrap(True)
        self.unchanged_label.setStyleSheet("color: #E0E0E0; font-size: 13px; padding: 5px;")
        self.unchanged_layout.addWidget(self.unchanged_label)
        
        self.layout.addWidget(self.unchanged_group)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_widget = DraggableNodeContainer()
        self.columns_layout = QHBoxLayout(self.scroll_widget)
        self.columns_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.scroll_area.setWidget(self.scroll_widget)
        
        self.scroll_widget.nodeMoved.connect(self.on_node_moved)
        self.scroll_widget.nodeSwapped.connect(self.on_node_swapped)
        
        self.layout.addWidget(self.scroll_area)
        
        self.node_count = 0 
        self.add_column(initial_loras)
        
        QTimer.singleShot(50, self.adjust_perfect_height)
        
    def adjust_perfect_height(self):
        if self.columns_layout.count() > 0:
            first_col = self.columns_layout.itemAt(0).widget()
            if first_col:
                margins = self.layout.contentsMargins()
                
                target_h = first_col.sizeHint().height() + self.unchanged_group.sizeHint().height() + margins.top() + margins.bottom() + 75
                
                screen_h = self.screen().availableGeometry().height()
                
                self.resize(950, min(target_h, screen_h - 100))
        
    def add_column(self, loras, prev_loras=None):
        copied_loras = [list(l) for l in loras]
        col_widget = LoraColumnWidget(self.main_app, copied_loras, self.node_count, prev_loras, self)
        col_widget.confirmClicked.connect(self.on_column_confirmed)
        col_widget.deleteClicked.connect(self.on_column_deleted)
        self.columns_layout.addWidget(col_widget)
        
        self.node_count += 1
        
        QTimer.singleShot(50, lambda: self.scroll_area.horizontalScrollBar().setValue(self.scroll_area.horizontalScrollBar().maximum()))
        self.update_unchanged_area()                       

    def update_unchanged_area(self):
        if self.columns_layout.count() == 0:
            self.unchanged_label.setText("暂无节点数据")
            return
            
        genesis_w = self.columns_layout.itemAt(0).widget()
        if not genesis_w or not hasattr(genesis_w, 'loras'):
            return
            
        genesis_dict = {l[0]: str(l[1]) for l in genesis_w.loras}
        changed_loras = set()
        
        for i in range(self.columns_layout.count()):
            w = self.columns_layout.itemAt(i).widget()
            if not w or not hasattr(w, 'loras'):
                continue
                
            for l in w.loras:
                name = l[0]
                base_w = str(l[1])
                target_w = str(l[2])
                
                if name in genesis_dict:
                    if base_w != genesis_dict[name] or target_w != genesis_dict[name]:
                        changed_loras.add(name)
                        
        unchanged_names = [name for name in genesis_dict.keys() if name not in changed_loras]
        
        if unchanged_names:
            display_text = "   |   ".join([f"📦 {name}" for name in unchanged_names])
            self.unchanged_label.setText(display_text)
            self.unchanged_label.setStyleSheet("color: #81C784; font-size: 13px; padding: 5px; font-weight: bold;")
        else:
            self.unchanged_label.setText("所有 Lora 均已发生过推演变动")
            self.unchanged_label.setStyleSheet("color: #9E9E9E; font-size: 13px; padding: 5px;")

    def open_lock_settings(self):
        dialog = LoraLockSettingsDialog(self.locked_lora_params, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.locked_lora_params = dialog.get_result()
            if self.filter_btn.isChecked():
                self.toggle_filter()

    def on_lock_values_toggled(self):
        is_locked = self.lock_values_btn.isChecked()
        self.filter_combo.setEnabled(not is_locked)
        self.filter_label.setStyleSheet("color: #555;" if is_locked else "")
        if self.filter_btn.isChecked():
            self.toggle_filter()

    def toggle_filter(self):
        if self.filter_btn.isChecked():
            is_lock_mode = hasattr(self, 'lock_values_btn') and self.lock_values_btn.isChecked()
            
            if is_lock_mode:
                locked_reqs = {k: v["weight"] for k, v in self.locked_lora_params.items() if v["is_locked"]}
                
                for i in range(self.columns_layout.count()):
                    w = self.columns_layout.itemAt(i).widget()
                    if not w: continue
                    
                    match = True
                    if locked_reqs:
                        node_lora_dict = {l[0]: str(l[1]) for l in w.loras}
                        for req_name, req_weight in locked_reqs.items():
                            if req_name not in node_lora_dict:
                                match = False; break
                            
                            try:
                                if float(node_lora_dict[req_name]) != float(req_weight):
                                    match = False; break
                            except:
                                if node_lora_dict[req_name].strip() != req_weight.strip():
                                    match = False; break
                    w.setVisible(match)
                    w.refresh_list()              
            else:
                target_lora = self.filter_combo.currentText()
                genesis_w = self.columns_layout.itemAt(0).widget()
                if not genesis_w: return
                
                genesis_base = {l[0]: str(l[1]) for l in genesis_w.loras if l[0] != target_lora}
                
                for i in range(self.columns_layout.count()):
                    w = self.columns_layout.itemAt(i).widget()
                    if not w: continue
                    
                    match = True
                    for l in w.loras:
                        name, base_weight = l[0], str(l[1])
                        if name != target_lora and name in genesis_base:
                            try:
                                if float(genesis_base[name]) != float(base_weight): match = False; break
                            except:
                                if genesis_base[name] != base_weight: match = False; break
                    w.setVisible(match)
                    w.refresh_list()            
        else:
            for i in range(self.columns_layout.count()):
                w = self.columns_layout.itemAt(i).widget()
                if w: 
                    w.setVisible(True)
                    w.refresh_list()            
                
        self.reindex_columns()
        self.update_preview_if_open()

    def save_evolution(self):
        if self.columns_layout.count() == 0: return
        
        genesis_w = self.columns_layout.itemAt(0).widget()
        lora_names = [l[0] for l in genesis_w.loras]
        lora_names_str = ",".join(lora_names)
        
        nodes_data = []
        for i in range(self.columns_layout.count()):
            w = self.columns_layout.itemAt(i).widget()
            if not w: continue
            nodes_data.append({
                "loras": w.loras,
                "node_index": w.node_index,
                "prev_loras_dict": w.prev_loras_dict,
                "is_excluded": getattr(w, 'is_excluded', False)
            })
            
        nodes_json = json.dumps(nodes_data, ensure_ascii=False)
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        cursor = self.main_app.db_conn.cursor()
        cursor.execute('''
            INSERT INTO evolution_saves (folder_path, save_time, lora_names, nodes_data)
            VALUES (?, ?, ?, ?)
        ''', (self.main_app.current_folder, now_str, lora_names_str, nodes_json))
        self.main_app.db_conn.commit()
        
        QMessageBox.information(self, "保存成功", "当前演化树已成功存入本地数据库！")

    def load_evolution(self):
        dialog = EvolutionLoadDialog(self.main_app, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            nodes_data = dialog.selected_nodes_data
            if not nodes_data: return
            
            while self.columns_layout.count():
                item = self.columns_layout.takeAt(0)
                w = item.widget()
                if w: w.deleteLater()
                
            self.node_count = 0
            self.filter_btn.setChecked(False)           
            
            for n_data in nodes_data:
                col = LoraColumnWidget(self.main_app, [], n_data["node_index"], None, self)
                col.loras = n_data["loras"]
                col.prev_loras_dict = n_data["prev_loras_dict"]
                col.is_excluded = n_data.get("is_excluded", False)
                col.confirmClicked.connect(self.on_column_confirmed)
                col.deleteClicked.connect(self.on_column_deleted)
                
                col.refresh_list()
                col.find_matching_image()
                self.columns_layout.addWidget(col)
                self.node_count += 1
                
            self.reindex_columns()
            
            if self.columns_layout.count() > 0:
                self.filter_combo.clear()
                gen_loras = self.columns_layout.itemAt(0).widget().loras
                for l in gen_loras:
                    self.filter_combo.addItem(l[0])
                    
            QTimer.singleShot(50, self.adjust_perfect_height)

    def smart_calculate(self):
        if self.columns_layout.count() == 0:
            return
            
        genesis_w = self.columns_layout.itemAt(0).widget()
        if not genesis_w: return
        
        genesis_loras = [(l[0], l[1]) for l in genesis_w.loras]
        genesis_dict = {n: str(w) for n, w in genesis_loras}
        genesis_names = [n for n, w in genesis_loras]                  
        
        folder = self.main_app.current_folder
        if not folder or not os.path.exists(folder):
            return
            
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        matches = []
        
        for f in files:
            path = os.path.join(folder, f)
            img_loras = self.main_app._get_image_loras(path)
            img_dict = {n: str(w) for n, w in img_loras}
            
            if set(img_dict.keys()) != set(genesis_names):
                continue
                
            diff_found = False
            first_diff_idx = 9999
            first_diff_val = 9999.0
            
            for idx, name in enumerate(genesis_names):
                gw = genesis_dict[name]
                iw = img_dict.get(name, "0")
                
                is_diff = False
                val = 9999.0
                try:
                    if float(gw) != float(iw):
                        is_diff = True
                        val = float(iw)
                except:
                    if gw.strip() != iw.strip():
                        is_diff = True
                        val = 9999.0                   
                        
                if is_diff:
                    diff_found = True
                    if idx < first_diff_idx:
                        first_diff_idx = idx
                        first_diff_val = val
                        
            if diff_found:
                matches.append((first_diff_idx, first_diff_val, img_dict))
                
        if not matches:
            QMessageBox.information(self, "智能计算", "当前文件夹未找到与创世节点结构一致且发生参数突变的图片。")
            return
            
        matches.sort(key=lambda x: (x[0], x[1]))
        
        while self.columns_layout.count() > 1:
            item = self.columns_layout.takeAt(1)
            w = item.widget()
            if w: 
                w.hide()
                w.setParent(None)
                w.deleteLater()
                
        self.node_count = 1
        self.filter_btn.setChecked(False)           
        
        for m in matches:
            img_dict = m[2]
            new_loras_ordered = [(name, img_dict[name]) for name in genesis_names]
            self.add_column(new_loras_ordered, prev_loras=genesis_loras)
            
        self.reindex_columns()
        QTimer.singleShot(50, self.adjust_perfect_height)
        QMessageBox.information(self, "计算完成", f"智能匹配并排序成功，已生成 {len(matches)} 个衍生节点！")

    def on_column_confirmed(self, new_loras, prev_loras):
        self.add_column(new_loras, prev_loras=prev_loras)
        
    def on_column_deleted(self, col_widget):
        self.columns_layout.removeWidget(col_widget)
        col_widget.deleteLater()
        QTimer.singleShot(50, self.reindex_columns)

    def on_node_moved(self, src_idx, dest_idx):
        item = self.columns_layout.takeAt(src_idx)
        widget = item.widget()
        self.columns_layout.insertWidget(dest_idx, widget)
        QTimer.singleShot(50, self.reindex_columns)

    def on_node_swapped(self, idx1, idx2):
        if idx1 > idx2: idx1, idx2 = idx2, idx1
        
        item2 = self.columns_layout.takeAt(idx2)
        w2 = item2.widget()
        item1 = self.columns_layout.takeAt(idx1)
        w1 = item1.widget()
        
        self.columns_layout.insertWidget(idx1, w2)
        self.columns_layout.insertWidget(idx2, w1)
        
        QTimer.singleShot(50, self.reindex_columns)
        
    def reindex_columns(self):
        self.node_count = 0
        last_visible_w = None                                     
        
        for i in range(self.columns_layout.count()):
            w = self.columns_layout.itemAt(i).widget()
            if isinstance(w, LoraColumnWidget) and w.isVisible():
                
                w.node_index = self.node_count
                
                if self.node_count == 0:
                    w.setTitle("创世节点 (原图)")
                    w.prev_loras_dict = {}
                else:
                    w.setTitle(f"衍生推演节点 {self.node_count}")
                    if last_visible_w:
                        w.prev_loras_dict = {str(n): str(b_w) for n, b_w, t_w in last_visible_w.loras}
                    
                w.refresh_list()                  
                
                last_visible_w = w                                     
                self.node_count += 1
                
        self.update_preview_if_open()
        self.update_unchanged_area()

    def update_preview_if_open(self):
        if hasattr(self, 'preview_dialog') and self.preview_dialog.isVisible():
            nodes_data = []
            
            current_path = None
            if 0 <= self.preview_dialog.current_idx < len(self.preview_dialog.nodes_data):
                current_path = self.preview_dialog.nodes_data[self.preview_dialog.current_idx]["path"]
            
            idx = 0
            new_start_idx = 0
            for i in range(self.columns_layout.count()):
                w = self.columns_layout.itemAt(i).widget()
                if isinstance(w, LoraColumnWidget) and w.isVisible():
                    loras = [(l[0], l[1]) for l in w.loras]
                    if w.matched_image_path == current_path:
                        new_start_idx = idx
                    nodes_data.append({
                        "path": w.matched_image_path,
                        "loras": loras,
                        "title": w.title(),
                        "prev_loras_dict": w.prev_loras_dict,
                        "node_index": w.node_index,
                        "is_excluded": getattr(w, 'is_excluded', False),                 
                        "widget": w                                 
                    })
                    idx += 1
            
            if nodes_data:
                self.preview_dialog.update_data(new_start_idx, nodes_data)

    def open_node_preview(self, col_widget):
        nodes_data = []
        start_idx = 0
        idx = 0
        for i in range(self.columns_layout.count()):
            w = self.columns_layout.itemAt(i).widget()
            if isinstance(w, LoraColumnWidget) and w.isVisible():
                if w == col_widget:
                    start_idx = idx
                loras = [(l[0], l[1]) for l in w.loras]
                nodes_data.append({
                    "path": w.matched_image_path,
                    "loras": loras,
                    "title": w.title(),
                    "prev_loras_dict": w.prev_loras_dict,
                    "node_index": w.node_index,
                    "is_excluded": getattr(w, 'is_excluded', False),                       
                    "widget": w                                 
                })
                idx += 1
        
        if nodes_data:
            if not hasattr(self, 'preview_dialog') or not self.preview_dialog.isVisible():
                self.preview_dialog = NodePreviewDialog(start_idx, nodes_data, self)
                self.preview_dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
                self.preview_dialog.show()
            else:
                self.preview_dialog.update_data(start_idx, nodes_data)

class FloatingCompareListWidget(QListWidget):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)       
        self.setWrapping(False)        
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QListWidget { padding: 0px; margin: 0px; border: none; }")
        
        self.setFixedHeight(142) 
        self.setIconSize(QSize(60, 110)) 
        self.setSpacing(4) 
        
        self.setResizeMode(QListWidget.ResizeMode.Adjust) 
        self.setGridSize(QSize(64, 130))

        self.setDropIndicatorShown(True)
        self.setMovement(QListWidget.Movement.Snap)

        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        
        self.horizontalScrollBar().setStyleSheet("""
            QScrollBar:horizontal { height: 18px; background: #2D2D2D; margin: 0px 20px 0px 20px;}
            QScrollBar::handle:horizontal { background: #757575; border-radius: 9px; min-width: 30px; }
            QScrollBar::handle:horizontal:hover { background: #9E9E9E; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 20px; background: none; }
        """)

    def dragEnterEvent(self, event):
        source = event.source()
        if type(source).__name__ == 'ThumbListWidget':
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        elif isinstance(source, FloatingCompareListWidget):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        source = event.source()
        if type(source).__name__ == 'ThumbListWidget':
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        elif isinstance(source, FloatingCompareListWidget):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.source() == self:
            drop_pos = event.position().toPoint()
            target_item = self.itemAt(drop_pos)
            dragged_item = self.currentItem()

            if target_item and dragged_item and target_item != dragged_item:
                source_row = self.row(dragged_item)
                target_row = self.row(target_item)

                if source_row > target_row:
                    item_source = self.takeItem(source_row)
                    item_target = self.takeItem(target_row)
                    self.insertItem(target_row, item_source)
                    self.insertItem(source_row, item_target)
                else:
                    item_target = self.takeItem(target_row)
                    item_source = self.takeItem(source_row)
                    self.insertItem(source_row, item_target)
                    self.insertItem(target_row, item_source)
                
                self.setCurrentItem(dragged_item)
                
                self.setMovement(QListWidget.Movement.Static)
                self.setMovement(QListWidget.Movement.Snap)

                event.setDropAction(Qt.DropAction.IgnoreAction)
                event.accept()
                
                self.recalculate_badges()
            else:
                event.setDropAction(Qt.DropAction.IgnoreAction)
                event.accept()
        else:
            super().dropEvent(event)
            
            for i in range(self.count()):
                item = self.item(i)
                if not item.data(Qt.ItemDataRole.UserRole):            
                    file_name = item.toolTip()
                    if file_name:
                        abs_path = os.path.normpath(os.path.join(self.main_app.current_folder, file_name))
                        item.setData(Qt.ItemDataRole.UserRole, abs_path)
            
            self.recalculate_badges()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.pos())
            if item:
                current_state = item.data(Qt.ItemDataRole.UserRole + 1)
                item.setData(Qt.ItemDataRole.UserRole + 1, not current_state) 
                self.recalculate_badges()
                return
        super().mouseDoubleClickEvent(event)

    def recalculate_badges(self):
        """遍历行内所有图片，先将绿标图统一提取到左边，然后再按物理位置从左到右打上 1, 2, 3... 序号"""
        marked_items = []
        unmarked_items = []
        
        while self.count() > 0:
            item = self.takeItem(0)
            is_marked_for_badge = item.data(Qt.ItemDataRole.UserRole + 1)
            if is_marked_for_badge:
                marked_items.append(item)
            else:
                unmarked_items.append(item)
                
        for item in marked_items:
            self.addItem(item)
        for item in unmarked_items:
            self.addItem(item)

        current_badge_num = 1
        for i in range(self.count()):
            item = self.item(i)
            is_marked = item.data(Qt.ItemDataRole.UserRole + 1)
            if is_marked:
                item.setData(Qt.ItemDataRole.UserRole + 2, current_badge_num)
                current_badge_num += 1
            else:
                item.setData(Qt.ItemDataRole.UserRole + 2, 0)
                
        self.viewport().update()
        
        if hasattr(self.main_app, 'floating_compare_win') and getattr(self.main_app.floating_compare_win, 'hint_btn', None):
            if self.main_app.floating_compare_win.hint_btn.isChecked() and hasattr(self.main_app, 'list_widget'):
                self.main_app.list_widget.viewport().update()

    def keyPressEvent(self, event):
        current_row = self.currentRow()
        total_count = self.count()
        
        target_row = -1
        if event.key() == Qt.Key.Key_Left:
            if current_row > 0:
                target_row = current_row - 1
            event.accept()
        elif event.key() == Qt.Key.Key_Right:
            if current_row < total_count - 1:
                target_row = current_row + 1
            event.accept()
        else:
            super().keyPressEvent(event)
            return

        if target_row != -1:
            self.setCurrentRow(target_row)
            self.itemClicked.emit(self.item(target_row))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            item = self.itemAt(event.pos())
            if item:
                menu = QMenu(self)
                remove_action = menu.addAction("❌ 移除")
                jump_action = menu.addAction("🔗 跳转到")
                action = menu.exec(self.mapToGlobal(event.pos()))
                
                if action == remove_action:
                    self.takeItem(self.row(item))
                    self.recalculate_badges()
                elif action == jump_action:
                    file_name = item.toolTip()
                    if file_name and hasattr(self.main_app, 'list_widget'):
                        main_list = self.main_app.list_widget
                        main_list.clearSelection()             
                        for i in range(main_list.count()):
                            m_item = main_list.item(i)
                            if m_item.toolTip() == file_name:
                                main_list.setCurrentItem(m_item)
                                m_item.setSelected(True)
                                main_list.scrollToItem(m_item, QAbstractItemView.ScrollHint.PositionAtCenter)
                                self.main_app.raise_()
                                self.main_app.activateWindow()
                                break
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i in range(self.count()):
            item = self.item(i)
            badge_num = item.data(Qt.ItemDataRole.UserRole + 2)
            if badge_num and badge_num > 0:
                rect = self.visualItemRect(item)
                painter.setBrush(QBrush(QColor("#4CAF50")))       
                painter.setPen(Qt.PenStyle.NoPen)
                radius = 11         
                cx = rect.right() - radius - 5
                cy = rect.top() + radius + 5
                painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                painter.setPen(QColor("white"))
                font = QFont("Arial", 9, QFont.Weight.Bold)       
                painter.setFont(font)
                painter.drawText(QRect(cx - radius, cy - radius, radius * 2, radius * 2), Qt.AlignmentFlag.AlignCenter, str(badge_num))
        painter.end()

class FloatingRowWidget(QWidget):
    def __init__(self, main_app, name, is_default=False, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.name = name
        self.is_default = is_default
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(2, 2, 2, 2)       
        self.layout.setSpacing(2)       
        
        self.header_layout = QHBoxLayout()
        self.name_lbl = QLabel(name)
        self.name_lbl.setStyleSheet("font-weight: bold; font-size: 14px; color: #FF9800;")
        
        btn_style = "padding: 2px 8px; background-color: #757575; color: white; border-radius: 3px; font-size: 11px;"
        
        self.rename_btn = QPushButton("重命名")
        self.rename_btn.setStyleSheet(btn_style)
        self.rename_btn.clicked.connect(self.rename)
        
        self.header_layout.addWidget(self.name_lbl)
        self.header_layout.addWidget(self.rename_btn)
        
        if not self.is_default:
            self.del_btn = QPushButton("❌ 删除")
            self.del_btn.setStyleSheet(btn_style.replace("#757575", "#F44336"))
            self.del_btn.clicked.connect(self.delete_self)
            self.header_layout.addWidget(self.del_btn)
            
        self.header_layout.addStretch()
        self.layout.addLayout(self.header_layout)
        
        self.list_widget = FloatingCompareListWidget(self.main_app)
        self.list_widget.itemClicked.connect(self.on_item_clicked)
        self.layout.addWidget(self.list_widget)
        
    def rename(self):
        new_name, ok = QInputDialog.getText(self, "重命名", "输入新名称:", text=self.name)
        if ok and new_name.strip():
            self.name = new_name.strip()
            self.name_lbl.setText(self.name)
            
    def delete_self(self):
        reply = QMessageBox.question(self, "确认删除", f"确定要删除对比列 '{self.name}' 吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.setParent(None)
            self.deleteLater()
            
    def on_item_clicked(self, item):
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        if not file_path:
            file_name = item.toolTip()
            if file_name:
                file_path = os.path.normpath(os.path.join(self.main_app.current_folder, file_name))
        
        if file_path and os.path.exists(file_path):
            
            file_name = os.path.basename(file_path)
            if hasattr(self.main_app, 'list_widget'):
                main_list = self.main_app.list_widget
                current_selected = main_list.selectedItems()
                if not current_selected or current_selected[0].toolTip() != file_name:
                    main_list.clearSelection()
                    for i in range(main_list.count()):
                        m_item = main_list.item(i)
                        if m_item.toolTip() == file_name:
                            main_list.setCurrentItem(m_item)
                            m_item.setSelected(True)
                            main_list.scrollToItem(m_item, QAbstractItemView.ScrollHint.PositionAtCenter)
                            break
                            
            if hasattr(self.main_app, 'update_recipe_panel'):
                self.main_app.update_recipe_panel(file_path)

            self.main_app.current_original_pixmap = QPixmap(file_path)
            self.main_app.scale_slider.setEnabled(True)
            self.main_app.fit_button.setEnabled(True)
            
            if self.main_app.fit_button.isChecked():
                self.main_app.fit_to_window_action()
            else:
                self.main_app.scale_image(100)
            
            self.main_app.image_display_widget.show()
            self.main_app.image_display_widget.raise_()


class FloatingCompareDialog(QDialog):
    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("悬浮对比") 
        
        self.resize(500, 800) 
        self.setModal(False)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)       
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(5, 5, 5, 5)       
        
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(5)
        
        btn_style = "color: white; font-weight: bold; padding: 5px 10px; border-radius: 4px; font-size: 12px;"
        
        self.add_btn = QPushButton("➕ 新增列")
        self.add_btn.setStyleSheet("background-color: #4CAF50; " + btn_style)
        self.add_btn.clicked.connect(self.add_row)
        self.toolbar.addWidget(self.add_btn)
        
        self.clear_btn = QPushButton("🗑️ 清空")
        self.clear_btn.setStyleSheet("background-color: #F44336; " + btn_style)
        self.clear_btn.clicked.connect(self.clear_all)
        self.toolbar.addWidget(self.clear_btn)
        
        self.hint_btn = QPushButton("已归类提示")
        self.hint_btn.setCheckable(True)
        self.hint_btn.setStyleSheet("""
            QPushButton:checked { background-color: #FF9800; """ + btn_style + """ }
            QPushButton { background-color: #757575; """ + btn_style + """ }
        """)
        self.hint_btn.clicked.connect(self.on_hint_toggled)
        self.toolbar.addWidget(self.hint_btn)
        
        self.toolbar.addStretch()
        self.layout.addLayout(self.toolbar)
        
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("QScrollArea { border: none; }")       
        self.scroll_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.scroll_widget)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)       
        self.rows_layout.setSpacing(10)           
        self.scroll_area.setWidget(self.scroll_widget)
        self.layout.addWidget(self.scroll_area)
        
        self.load_data()           
        
    def add_row(self, name=None, is_default=False):
        if not name:
            name = f"对比列 {self.rows_layout.count() + 1}"
        row_widget = FloatingRowWidget(self.main_app, name, is_default)
        self.rows_layout.addWidget(row_widget)
        return row_widget
        
    def clear_all(self):
        reply = QMessageBox.question(self, "确认清空", "确定要清空所有对比列中的图片吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            for i in range(self.rows_layout.count()):
                w = self.rows_layout.itemAt(i).widget()
                if w: w.list_widget.clear()
            
    def on_hint_toggled(self):
        if hasattr(self.main_app, 'list_widget'):
            self.main_app.list_widget.viewport().update()

    def load_data(self):
        data_str = self.main_app.settings.value("floating_compare_data_v2", None)                   
        loaded = False
        if data_str:
            try:
                data = json.loads(data_str)
                if data:
                    for row_data in data:
                        row_w = self.add_row(row_data.get('name', '未命名'), row_data.get('is_default', False))
                        flw = row_w.list_widget
                        
                        flw.blockSignals(True)
                        
                        for item_data in row_data.get('items', []):
                            path = item_data.get('path') 
                            if path and os.path.exists(path):                                               
                                pixmap = QPixmap(path)
                                if not pixmap.isNull():
                                    scaled = pixmap.scaled(60, 110, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                                    icon = QIcon(scaled)
                                    item = QListWidgetItem(icon, item_data['display_name'])
                                    item.setToolTip(path)
                                    item.setData(Qt.ItemDataRole.UserRole, path)
                                    item.setData(Qt.ItemDataRole.UserRole + 1, item_data.get('is_marked', False))
                                    flw.addItem(item)
                        
                        flw.blockSignals(False)
                        flw.recalculate_badges()
                        
                    loaded = True
            except Exception as e:
                print(f"加载悬浮窗记忆失败: {e}")
                
        if not loaded:
            for name in ["A", "B", "C", "D"]:
                self.add_row(name, True)
            
    def save_data(self):
        data = []
        for i in range(self.rows_layout.count()):
            w = self.rows_layout.itemAt(i).widget()
            if not w: continue
            row_data = {
                'name': w.name,
                'is_default': w.is_default,
                'items': []
            }
            flw = w.list_widget
            for j in range(flw.count()):
                item = flw.item(j)
                
                path = item.data(Qt.ItemDataRole.UserRole)
                if not path:
                    file_name = item.toolTip()
                    path = os.path.normpath(os.path.join(self.main_app.current_folder, file_name)) if file_name else ""
                
                row_data['items'].append({
                    'path': path,                             
                    'is_marked': item.data(Qt.ItemDataRole.UserRole + 1) or False, 
                    'display_name': item.text()
                })
            data.append(row_data)
        self.main_app.settings.setValue("floating_compare_data_v2", json.dumps(data))
        
    def closeEvent(self, event):
        self.save_data()
        if hasattr(self.main_app, 'float_compare_btn'):
            self.main_app.float_compare_btn.setChecked(False)
        super().closeEvent(event)


# --- 新增：便签相关组件 ---
class NoteSwitchControl(QWidget):
    toggled = pyqtSignal(bool)
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(50, 24)
        self._is_checked = False
        self._bg_color_off = QColor("#F44336")
        self._bg_color_on = QColor("#4CAF50")
        self._circle_color = QColor("#FFFFFF")
        
    def isChecked(self):
        return self._is_checked
        
    def setChecked(self, checked):
        self._is_checked = checked
        self.update()
        self.toggled.emit(self._is_checked)
        
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._is_checked)
            super().mousePressEvent(event)
            
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg_color = self._bg_color_on if self._is_checked else self._bg_color_off
        painter.setBrush(QBrush(bg_color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(0, 0, self.width(), self.height(), 12, 12)
        painter.setBrush(QBrush(self._circle_color))
        circle_radius = 20
        if self._is_checked:
            painter.drawEllipse(self.width() - circle_radius - 2, 2, circle_radius, circle_radius)
        else:
            painter.drawEllipse(2, 2, circle_radius, circle_radius)
        painter.end()

class NoteWidget(QWidget):
    deleted = pyqtSignal(object)
    edited = pyqtSignal(object, str)
    def __init__(self, note_id, text, parent=None):
        super().__init__(parent)
        self.note_id = note_id
        self.text = text
        self.init_ui()
        
    def init_ui(self):
        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(10, 6, 6, 6)
        self.layout.setSpacing(10)
        
        # 玻璃质感UI
        self.setStyleSheet("""
            NoteWidget {
                background-color: rgba(30, 30, 30, 160);
                border: 1px solid rgba(255, 255, 255, 60);
                border-radius: 8px;
            }
            QLabel {
                color: #FFFFFF;
                font-weight: bold;
                font-size: 13px;
                background: transparent;
                border: none;
            }
            QPushButton {
                background-color: transparent;
                color: #F44336;
                font-weight: bold;
                font-size: 14px;
                border: none;
            }
            QPushButton:hover {
                color: #D32F2F;
            }
        """)
        
        self.lbl = QLabel(self.text)
        self.lbl.setWordWrap(True)
        self.lbl.setMaximumWidth(300)
        self.layout.addWidget(self.lbl)
        
        self.btn_del = QPushButton("❌")
        self.btn_del.setFixedSize(20, 20)
        self.btn_del.clicked.connect(self.on_delete)
        self.layout.addWidget(self.btn_del, 0, Qt.AlignmentFlag.AlignTop)
        
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            new_text, ok = QInputDialog.getText(self, "修改便签", "请输入新的便签内容:", text=self.text)
            if ok and new_text.strip():
                self.text = new_text.strip()
                self.lbl.setText(self.text)
                self.edited.emit(self, self.text)
        super().mouseDoubleClickEvent(event)
        
    def on_delete(self):
        reply = QMessageBox.question(self, "确认删除", "确定要删除这条便签吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.deleted.emit(self)
# --- 新增结束 ---

class ImageManagerApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI绘画管理插件 - 图片对比工具")
        self.resize(1000, 600)

        self.settings = QSettings("AICreator", "ImageManager")
        self.root_path = self.settings.value("root_path", "")
        self.thumb_percent = int(self.settings.value("thumb_percent", 10))        
        self.current_folder = ""

        self.init_ui()
        
        self.init_db()
        self.load_scores_from_db()
        self.load_combo_list_history_from_db()                            
        self.load_active_combos_from_db()                                 
        
        if self.root_path and os.path.exists(self.root_path):
            self.load_root_directory(self.root_path)
            
        last_folder = self.settings.value("last_selected_folder", "")
        if last_folder and os.path.exists(last_folder):
            self.current_folder = last_folder
            self.current_lora_groups = []
            self.lora_group_order_dict = {}
            self.backup_folder_states = None
            self.reference_file = None 
            
            QTimer.singleShot(10, lambda: self.load_images(last_folder))
            
            def set_tree_selection():
                idx = self.file_model.index(last_folder)
                if idx.isValid():
                    self.tree_view.setCurrentIndex(idx)
                    self.tree_view.scrollTo(idx)
            QTimer.singleShot(200, set_tree_selection)
                
        QTimer.singleShot(100, self.apply_tree_view_state)

    def init_ui(self):
        toolbar = QToolBar("Main Toolbar")
        self.addToolBar(toolbar)

        set_dir_action = QAction("设置根目录", self)
        set_dir_action.triggered.connect(self.choose_root_directory)
        toolbar.addAction(set_dir_action)

        settings_action = QAction("缩略图设置", self)
        settings_action.triggered.connect(self.open_settings)
        toolbar.addAction(settings_action)

        refresh_action = QAction("刷新当前文件夹", self)
        refresh_action.triggered.connect(self.refresh_current_folder)
        toolbar.addAction(refresh_action)

        self.compare_btn = QPushButton("对比模式")
        self.compare_btn.setCheckable(True)
        self.compare_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        self.compare_btn.clicked.connect(self.toggle_compare_mode)
        toolbar.addWidget(self.compare_btn)

        self.float_compare_btn = QPushButton("悬浮对比")
        self.float_compare_btn.setCheckable(True)
        self.float_compare_btn.setStyleSheet("""
            QPushButton:checked { background-color: #E91E63; color: white; font-weight: bold; border: 1px solid #C2185B; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton { background-color: #2196F3; color: white; font-weight: bold; border: 1px solid #1976D2; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
        """)
        self.float_compare_btn.clicked.connect(self.toggle_floating_compare)
        toolbar.addWidget(self.float_compare_btn)

        self.score_btn = QPushButton("评分模式")
        self.score_btn.setCheckable(True)
        self.score_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        self.score_btn.clicked.connect(self.toggle_scoring_mode)
        toolbar.addWidget(self.score_btn)

        self.search_btn = QPushButton("检索 Lora")
        self.search_btn.setStyleSheet("""
            QPushButton {
                background-color: #9C27B0; 
                color: white; 
                font-weight: bold;
                border: 1px solid #7B1FA2;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
        """)
        self.search_btn.clicked.connect(self.open_search_dialog)
        toolbar.addWidget(self.search_btn)

        self.toolbox_btn = QPushButton("工具箱")
        self.toolbox_btn.setStyleSheet("""
            QPushButton {
                background-color: #FF9800; 
                color: white; 
                font-weight: bold;
                border: 1px solid #F57C00;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton:hover { background-color: #FB8C00; }
        """)
        self.toolbox_btn.clicked.connect(self.open_toolbox)
        toolbar.addWidget(self.toolbox_btn)
        self.pose_btn = QPushButton("姿势")
        self.pose_btn.setStyleSheet("""
            QPushButton {
                background-color: #E91E63; /* 醒目的玫红 */
                color: white; 
                font-weight: bold;
                border: 1px solid #C2185B;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton:hover { background-color: #D81B60; }
        """)
        self.pose_btn.clicked.connect(self.open_pose_window)
        toolbar.addWidget(self.pose_btn)

        self.contrast_group_btn = QPushButton("对比组")
        self.contrast_group_btn.setCheckable(True)
        self.contrast_group_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #E91E63; /* 醒目的粉红色 */
                color: white; 
                font-weight: bold;
                border: 2px solid #C2185B;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton {
                background-color: #9E9E9E; 
                color: white; 
                font-weight: bold;
                border: 1px solid #757575;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton:hover { background-color: #BDBDBD; }
        """)
        self.contrast_group_btn.clicked.connect(self.toggle_contrast_group_mode)
        toolbar.addWidget(self.contrast_group_btn)

        self.group_lora_btn = QPushButton("Lora 归类")
        self.group_lora_btn.setCheckable(True)                  
        self.group_lora_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #2196F3; /* 开启时亮起蓝底高光 */
                color: white; 
                font-weight: bold;
                border: 2px solid #0D47A1;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton {
                background-color: #03A9F4; /* 关闭时普通状态 */
                color: white; 
                font-weight: bold;
                border: 1px solid #0288D1;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 5px;
            }
            QPushButton:hover { background-color: #29B6F6; }
        """)
        self.group_lora_btn.clicked.connect(self.group_by_lora)
        toolbar.addWidget(self.group_lora_btn)
        self.single_lora_btn = QPushButton("单LORA")
        self.single_lora_btn.setCheckable(True)
        self.single_lora_btn.setStyleSheet("""
            QPushButton:checked { background-color: #9C27B0; color: white; font-weight: bold; border: 2px solid #7B1FA2; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton { background-color: #BA68C8; color: white; font-weight: bold; border: 1px solid #AB47BC; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:hover { background-color: #CE93D8; }
        """)
        self.single_lora_btn.clicked.connect(self.toggle_single_lora_mode)
        toolbar.addWidget(self.single_lora_btn)

        self.single_lora_global_btn = QPushButton("全部项目(全局)")
        self.single_lora_global_btn.setCheckable(True)            
        self.single_lora_global_btn.setStyleSheet("""
            QPushButton:checked { background-color: #FF9800; color: white; font-weight: bold; border: 2px solid #F57C00; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton { background-color: #757575; color: white; font-weight: bold; border: 1px solid #616161; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:hover { background-color: #9E9E9E; }
        """)
        self.single_lora_global_btn.clicked.connect(self.refresh_single_lora_display)
        toolbar.addWidget(self.single_lora_global_btn)

        # --- 新增：绿标开关滑块 ---
        self.green_mark_switch = QPushButton("开启绿标")
        self.green_mark_switch.setCheckable(True)
        self.green_mark_switch.setChecked(True)
        self.green_mark_switch.setStyleSheet("""
            QPushButton:checked { background-color: #4CAF50; color: white; font-weight: bold; border: 2px solid #388E3C; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:!checked { background-color: #F44336; color: white; font-weight: bold; border: 2px solid #D32F2F; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:disabled { background-color: #9E9E9E; color: #E0E0E0; border: 2px solid #757575; }
        """)
        self.green_mark_switch.toggled.connect(self.on_green_mark_switch_toggled)
        toolbar.addWidget(self.green_mark_switch)
        
        # --- 新增：计算器按钮 ---
        self.calc_match_btn = QPushButton("🧮")
        self.calc_match_btn.setCheckable(True)
        self.calc_match_btn.setEnabled(False) 
        self.calc_match_btn.setStyleSheet("""
            QPushButton:checked { background-color: #E91E63; color: white; font-weight: bold; border: 2px solid #C2185B; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:!checked { background-color: #757575; color: white; font-weight: bold; border: 1px solid #616161; border-radius: 4px; padding: 4px 10px; margin-left: 5px; }
            QPushButton:disabled { background-color: #9E9E9E; color: #E0E0E0; border: 1px solid #757575; }
        """)
        self.calc_match_btn.toggled.connect(self.on_calc_match_toggled)
        toolbar.addWidget(self.calc_match_btn)
        # --- 新增结束 ---

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(splitter)

        left_splitter = QSplitter(Qt.Orientation.Vertical)

        self.tree_view = QTreeView()
        self.file_model = QFileSystemModel()
        self.file_model.setFilter(QDir.Filter.NoDotAndDotDot | QDir.Filter.AllDirs)           
        self.tree_view.setModel(self.file_model)
        self.tree_view.clicked.connect(self.on_tree_clicked)
        for i in range(1, 4):
            self.tree_view.hideColumn(i)
            
        self.tree_view.header().sectionDoubleClicked.connect(self.toggle_tree_view_size)
        self.tree_view_is_minimized = self.settings.value("tree_view_minimized", False, type=bool)
        self.left_splitter = left_splitter
        
        left_splitter.addWidget(self.tree_view)

        recipe_container = QWidget()
        recipe_container_layout = QVBoxLayout(recipe_container)
        recipe_container_layout.setContentsMargins(0, 0, 0, 0)
        
        recipe_top_layout = QHBoxLayout()
        
        self.show_only_lora_checkbox = QCheckBox("只显示 LORA")
        is_checked = self.settings.value("show_only_lora", False, type=bool)
        self.show_only_lora_checkbox.setChecked(is_checked)
        self.show_only_lora_checkbox.setStyleSheet("QCheckBox { font-weight: bold; color: #9C27B0; margin: 5px; }")
        self.show_only_lora_checkbox.stateChanged.connect(self.on_show_only_lora_changed)
        recipe_top_layout.addWidget(self.show_only_lora_checkbox)
        
        self.copy_params_btn = QPushButton("复制参数")
        self.copy_params_btn.setStyleSheet("""
            QPushButton {
                background-color: #2196F3; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 10px;
            }
            QPushButton:hover { background-color: #1976D2; }
        """)
        self.copy_params_btn.clicked.connect(self.copy_image_parameters)
        recipe_top_layout.addWidget(self.copy_params_btn)
        
        self.copy_seed_btn = QPushButton("复制种子")
        self.copy_seed_btn.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 10px;
            }
            QPushButton:hover { background-color: #388E3C; }
        """)
        self.copy_seed_btn.clicked.connect(self.copy_image_seed)
        recipe_top_layout.addWidget(self.copy_seed_btn)
        
        self.screenshot_btn = QPushButton("截图")
        self.screenshot_btn.setStyleSheet("""
            QPushButton {
                background-color: #E91E63; 
                color: white; 
                font-weight: bold;
                border-radius: 4px;
                padding: 4px 10px;
                margin-left: 10px;
            }
            QPushButton:hover { background-color: #D81B60; }
        """)
        self.screenshot_btn.setVisible(is_checked)                        
        self.screenshot_btn.clicked.connect(self.create_lora_screenshot)
        recipe_top_layout.addWidget(self.screenshot_btn)
        
        self.var_search_btn = QPushButton("变量搜索")
        self.var_search_btn.setCheckable(True)
        self.var_search_btn.setStyleSheet("""
            QPushButton:checked { background-color: #9C27B0; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
            QPushButton { background-color: #BA68C8; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
        """)
        self.var_search_btn.setVisible(is_checked)
        self.var_search_btn.clicked.connect(self.toggle_var_search)
        recipe_top_layout.addWidget(self.var_search_btn)
        
        self.freq_search_btn = QPushButton("同频搜索")
        self.freq_search_btn.setCheckable(True)
        self.freq_search_btn.setStyleSheet("""
            QPushButton:checked { background-color: #00BCD4; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
            QPushButton { background-color: #4DD0E1; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
        """)
        self.freq_search_btn.setVisible(is_checked)
        self.freq_search_btn.clicked.connect(self.toggle_freq_search)
        recipe_top_layout.addWidget(self.freq_search_btn)
        
        self.bidirectional_btn = QPushButton("双向对比")
        self.bidirectional_btn.setCheckable(True)
        self.bidirectional_btn.setStyleSheet("""
            QPushButton:checked { background-color: #E91E63; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
            QPushButton { background-color: #F06292; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 10px; }
        """)
        self.bidirectional_btn.setVisible(is_checked)
        self.bidirectional_btn.clicked.connect(self.toggle_bidirectional_compare)
        recipe_top_layout.addWidget(self.bidirectional_btn)
        
        self.prev_var_btn = QPushButton("上一个")
        self.prev_var_btn.setStyleSheet("background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 5px;")
        self.prev_var_btn.setVisible(False)
        self.prev_var_btn.clicked.connect(self.on_prev_var_match)
        recipe_top_layout.addWidget(self.prev_var_btn)
        
        self.next_var_btn = QPushButton("下一个")
        self.next_var_btn.setStyleSheet("background-color: #757575; color: white; font-weight: bold; border-radius: 4px; padding: 4px 10px; margin-left: 5px;")
        self.next_var_btn.setVisible(False)
        self.next_var_btn.clicked.connect(self.on_next_var_match)
        recipe_top_layout.addWidget(self.next_var_btn)
        
        recipe_top_layout.addStretch()                
        
        recipe_container_layout.addLayout(recipe_top_layout)

        self.recipe_scroll_area = QScrollArea()
        self.recipe_scroll_area.setWidgetResizable(True)
        self.recipe_widget = QWidget()
        self.recipe_layout = QVBoxLayout(self.recipe_widget)
        self.recipe_layout.setAlignment(Qt.AlignmentFlag.AlignTop)           
        self.recipe_scroll_area.setWidget(self.recipe_widget)
        
        recipe_container_layout.addWidget(self.recipe_scroll_area)
        left_splitter.addWidget(recipe_container)
        
        left_splitter.setSizes([350, 400])              
        splitter.addWidget(left_splitter)

        list_container = QWidget()
        list_layout = QVBoxLayout(list_container)
        list_layout.setContentsMargins(0, 0, 0, 0)
        
        self.compare_slots_container = QWidget()
        compare_slots_layout = QHBoxLayout(self.compare_slots_container)
        
        self.slot1_label = QLabel("图 1")
        self.slot1_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.slot1_label.setMinimumSize(120, 120)                                 
        self.slot1_label.setStyleSheet("border: 2px solid orange; background-color: #2e2e2e; color: #aaaaaa;")
        
        vs_label = QLabel("VS")
        vs_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vs_font = QFont("Arial", 20, QFont.Weight.Bold)
        vs_label.setFont(vs_font)
        vs_label.setStyleSheet("color: orange;")
        
        self.slot2_label = QLabel("图 2")
        self.slot2_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.slot2_label.setMinimumSize(120, 120)                                 
        self.slot2_label.setStyleSheet("border: 2px solid orange; background-color: #2e2e2e; color: #aaaaaa;")
        
        compare_slots_layout.addWidget(self.slot1_label)
        compare_slots_layout.addWidget(vs_label)
        compare_slots_layout.addWidget(self.slot2_label)
        
        self.diff_text_edit = QTextEdit()
        self.diff_text_edit.setReadOnly(True)
        self.diff_text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #1e1e1e;
                color: #dddddd;
                border: 1px solid #555;
                border-radius: 4px;
                padding: 5px;
                font-family: Consolas, 'Microsoft YaHei';
                font-size: 13px;
            }
        """)
        self.diff_text_edit.setMinimumWidth(250)
        compare_slots_layout.addWidget(self.diff_text_edit)
        
        self.compare_slots_container.hide()                    
        list_layout.addWidget(self.compare_slots_container)
        
        self.compare_slots_container.installEventFilter(self)
        self.is_compare_maximized = False
        self.single_lora_list = QListWidget()
        self.single_lora_list.setViewMode(QListWidget.ViewMode.IconMode) 
        self.single_lora_list.setIconSize(QSize(60, 60))                   
        self.single_lora_list.setSpacing(10)         
        self.single_lora_list.setFlow(QListWidget.Flow.LeftToRight) 
        self.single_lora_list.setWrapping(False) 
        self.single_lora_list.setFixedHeight(120)               
        self.single_lora_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.single_lora_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.single_lora_list.setStyleSheet("""
            QListWidget { background-color: #2D2D2D; border: 1px solid #555; border-radius: 5px; padding: 2px; }
            QListWidget::item { padding: 5px 15px; border-radius: 4px; margin-right: 5px; background-color: #424242; color: white; font-weight: bold; }
            QListWidget::item:hover { background-color: #616161; }
            QListWidget::item:selected { background-color: #9C27B0; color: white; border: 1px solid #E91E63; }
        """)
        self.single_lora_list.itemClicked.connect(self.on_single_lora_clicked)
        
        self.single_lora_container = QWidget()
        single_lora_layout = QHBoxLayout(self.single_lora_container)
        single_lora_layout.setContentsMargins(0, 0, 0, 0)
        single_lora_layout.addWidget(self.single_lora_list)
        
        self.btn_export_best = QPushButton("🌟\n导\n出\n参\n数")
        self.btn_export_best.setFixedSize(50, 120)
        self.btn_export_best.setStyleSheet("background-color: #FF9800; color: white; font-weight: bold; border-radius: 5px;")
        self.btn_export_best.clicked.connect(self.export_best_params)
        single_lora_layout.addWidget(self.btn_export_best)
        
        self.single_lora_container.hide()       
        list_layout.addWidget(self.single_lora_container, 0)


        self.list_widget = ThumbListWidget(self)
        self.list_widget.itemsReordered.connect(self.on_items_reordered) 
        self.list_widget.itemSwapped.connect(self.on_item_swapped) 
        self.list_widget.itemsCleared.connect(self.on_items_cleared) 
        
        list_layout.addWidget(self.list_widget, 1)
        
        splitter.addWidget(list_container)

        self.image_display_widget = QWidget()
        self.image_display_widget.setWindowTitle("大图预览 - 可以自由拖拽") 
        self.image_display_widget.resize(600, 600)                  
        self.image_display_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus) 
        self.image_display_widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)                          
        image_layout = QVBoxLayout(self.image_display_widget)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        
        self.preview_container = QWidget()
        self.preview_layout = QHBoxLayout(self.preview_container)
        self.preview_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        self.large_image_label = QLabel("请在左侧选择图片")
        self.large_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        self.dual_label_1 = QLabel("图 1\n(点击激活并从左侧选择)")
        self.dual_label_1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dual_label_1.setStyleSheet("border: 3px solid #2196F3; background-color: #2e2e2e;")
        
        self.dual_label_2 = QLabel("图 2\n(点击激活并从左侧选择)")
        self.dual_label_2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dual_label_2.setStyleSheet("border: 3px solid transparent; background-color: #2e2e2e;")
        
        self.preview_layout.addWidget(self.large_image_label)
        self.preview_layout.addWidget(self.dual_label_1)
        self.preview_layout.addWidget(self.dual_label_2)
        
        self.dual_label_1.hide()
        self.dual_label_2.hide()
        
        self.scroll_area.setWidget(self.preview_container)
        
        self.is_dual_preview_mode = False
        self.dual_active_part = 1
        self.dual_pixmap_1 = None
        self.dual_pixmap_2 = None

        slider_layout = QHBoxLayout()
        slider_layout.addWidget(QLabel("大图缩放:"))
        
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(1, 100)               
        self.scale_slider.setValue(100)
        self.scale_slider.setEnabled(False)           
        self.scale_slider.valueChanged.connect(self.scale_image)
        slider_layout.addWidget(self.scale_slider)
        
        self.scale_label = QLabel("100%")
        slider_layout.addWidget(self.scale_label)

        self.fit_button = QPushButton("自适应窗口")
        self.fit_button.setEnabled(False)       
        self.fit_button.setCheckable(True)                        
        self.fit_button.setChecked(True)                 
        
        self.fit_button.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; /* 按下时变为绿色 */
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        
        self.fit_button.clicked.connect(self.fit_to_window_action)
        slider_layout.addWidget(self.fit_button)

        self.dual_preview_btn = QPushButton("双图预览")
        self.dual_preview_btn.setCheckable(True)
        self.dual_preview_btn.setStyleSheet("""
            QPushButton:checked {
                background-color: #9C27B0; 
                color: white; 
                font-weight: bold;
                border: 1px solid #7B1FA2;
                border-radius: 4px;
            }
        """)
        self.dual_preview_btn.clicked.connect(self.toggle_dual_preview_mode)
        slider_layout.addWidget(self.dual_preview_btn)

        self.split_compare_button = QPushButton("划线对比")
        self.split_compare_button.setEnabled(False)               
        self.split_compare_button.setCheckable(True)
        self.split_compare_button.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        self.split_compare_button.clicked.connect(self.toggle_split_compare_mode)
        slider_layout.addWidget(self.split_compare_button)

        self.lr_switch_button = QPushButton("左右键切换模式")
        self.lr_switch_button.setEnabled(False)               
        self.lr_switch_button.setCheckable(True)
        self.lr_switch_button.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        self.lr_switch_button.clicked.connect(self.toggle_lr_switch_mode)
        slider_layout.addWidget(self.lr_switch_button)
        
        self.current_lr_image = 1            

        self.onion_button = QPushButton("洋葱皮")
        self.onion_button.setEnabled(False)               
        self.onion_button.setCheckable(True)
        self.onion_button.setStyleSheet("""
            QPushButton:checked {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                border: 1px solid #388E3C;
                border-radius: 4px;
            }
        """)
        self.onion_button.clicked.connect(self.toggle_onion_mode)
        slider_layout.addWidget(self.onion_button)
        
        self.onion_base_image = 1         
        self.onion_overlay_visible = True         

        slider_layout.addWidget(QLabel(" 叠加透明度:"))
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)            
        self.opacity_slider.setValue(50)         
        self.opacity_slider.setEnabled(False)                
        self.opacity_slider.valueChanged.connect(self.update_opacity_label_and_display)
        slider_layout.addWidget(self.opacity_slider)
        
        self.opacity_label = QLabel("50%")
        slider_layout.addWidget(self.opacity_label)

        # --- 新增：便签滑动开关 ---
        slider_layout.addSpacing(15)
        self.notes_switch = NoteSwitchControl()
        self.notes_switch.toggled.connect(self.toggle_notes_display)
        slider_layout.addWidget(self.notes_switch)
        
        self.notes_switch_label = QLabel("关闭便签") # 修改初始文字
        self.notes_switch_label.setStyleSheet("color: #F44336; font-weight: bold;")
        slider_layout.addWidget(self.notes_switch_label)
        # --- 新增结束 ---

        image_layout.addWidget(self.scroll_area)
        image_layout.addLayout(slider_layout)

        self.image_display_widget.installEventFilter(self)

        # --- 新增：便签悬浮容器 ---
        self.notes_overlay = QWidget(self.scroll_area)
        self.notes_overlay_layout = QVBoxLayout(self.notes_overlay)
        self.notes_overlay_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        self.notes_overlay_layout.setContentsMargins(10, 10, 10, 10)
        self.notes_overlay.hide()
        
        original_resize = self.scroll_area.resizeEvent
        def new_resize(event):
            if original_resize:
                original_resize(event)
            self.update_notes_overlay_pos()
        self.scroll_area.resizeEvent = new_resize
        # --- 新增结束 ---


        # 固定左侧宽度，将最大化产生的所有多余空间全部分配给右侧图库（index 1）
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([250, 750])

        self.list_widget.itemSelectionChanged.connect(self.on_item_selection_changed)

        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self.show_context_menu)

        self.current_original_pixmap = None
        
        self.reference_file = None

        self.is_compare_mode = False
        self.compare_pixmap1 = None
        self.compare_pixmap2 = None
        self.compare_file1 = None                      
        self.compare_file2 = None                      
        self.scaled_compare_pixmap1 = None
        self.scaled_compare_pixmap2 = None
        self.current_split_x = -1                  
        
        self.large_image_label.setMouseTracking(True)             
        self.large_image_label.installEventFilter(self)           
        self.dual_label_1.installEventFilter(self)                    
        self.dual_label_2.installEventFilter(self)                    

        self.folder_states = {} 
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)
        self.matched_lora_files = set()                         
        
        self.contrast_groups = {}                                                  
        self.current_contrast_group = None
        self.is_contrast_group_mode = False
        
        self.folder_active_combos = {} 
        
        self.folder_combo_list_history = {}
        
        QApplication.instance().installEventFilter(self)

    # --- 新增：绿标开关事件与状态更新方法 ---
    def on_green_mark_switch_toggled(self, checked):
        if checked:
            self.green_mark_switch.setText("开启绿标")
            if hasattr(self, 'calc_match_btn'):
                self.calc_match_btn.setEnabled(False)
        else:
            self.green_mark_switch.setText("关闭绿标")
            if hasattr(self, 'calc_match_btn') and not getattr(self, '_in_other_mode_cache', False):
                self.calc_match_btn.setEnabled(True)
        if hasattr(self, 'current_folder') and self.current_folder:
            self.load_images(self.current_folder)

    def on_calc_match_toggled(self, checked):
        if checked:
            self.compute_pink_marks()
        if hasattr(self, 'list_widget'):
            self.list_widget.viewport().update()

    def compute_pink_marks(self):
        self.pink_mark_matches = {}
        if not hasattr(self, 'calc_match_btn') or not self.calc_match_btn.isChecked() or not self.calc_match_btn.isEnabled():
            return
            
        folder_path = getattr(self, 'current_folder', '')
        if not folder_path or not os.path.exists(folder_path):
            return
            
        states = getattr(self, 'folder_states', {}).get(folder_path, {})
        valid_extensions = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
        try:
            all_files = [f for f in os.listdir(folder_path) if os.path.splitext(f)[1].lower() in valid_extensions]
        except:
            return
            
        green_files = [f for f in all_files if states.get(f, 0) > 0]
        green_files.sort(key=lambda f: states[f])
        
        green_lora_sets = {}
        for idx, gf in enumerate(green_files):
            g_path = os.path.join(folder_path, gf)
            g_loras = self._get_image_loras(g_path)
            green_lora_sets[idx + 1] = {n for n, w in g_loras}
            
        other_files = [f for f in all_files if states.get(f, 0) <= 0]
        for f in other_files:
            f_path = os.path.join(folder_path, f)
            f_loras = self._get_image_loras(f_path)
            f_lora_set = {n for n, w in f_loras}
            
            matches = []
            for g_no, g_set in green_lora_sets.items():
                if f_lora_set == g_set and g_set: 
                    matches.append(g_no)
            if matches:
                self.pink_mark_matches[f] = matches

    def update_green_mark_switch_state(self):
        if not hasattr(self, 'green_mark_switch'): return
        in_other_mode = False
        if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked(): in_other_mode = True
        if hasattr(self, 'bidirectional_btn') and self.bidirectional_btn.isChecked(): in_other_mode = True
        if hasattr(self, 'var_search_btn') and self.var_search_btn.isChecked(): in_other_mode = True
        if hasattr(self, 'single_lora_btn') and self.single_lora_btn.isChecked(): in_other_mode = True
        if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked(): in_other_mode = True
        if getattr(self, 'is_contrast_group_mode', False): in_other_mode = True
        
        self._in_other_mode_cache = in_other_mode
        self.green_mark_switch.setEnabled(not in_other_mode)
        
        if in_other_mode:
            if hasattr(self, 'calc_match_btn'):
                self.calc_match_btn.setEnabled(False)
        else:
            if hasattr(self, 'calc_match_btn'):
                self.calc_match_btn.setEnabled(not self.green_mark_switch.isChecked())
    # --- 新增结束 ---

    def toggle_floating_compare(self):
        if self.float_compare_btn.isChecked():
            if not hasattr(self, 'floating_compare_win') or self.floating_compare_win is None:
                self.floating_compare_win = FloatingCompareDialog(self)
            self.floating_compare_win.show()
            self.floating_compare_win.raise_()
            self.floating_compare_win.activateWindow()
        else:
            if hasattr(self, 'floating_compare_win') and self.floating_compare_win:
                self.floating_compare_win.save_data()          
                self.floating_compare_win.hide()

    def choose_root_directory(self):
        folder = QFileDialog.getExistingDirectory(self, "选择根目录", self.root_path)
        if folder:
            self.root_path = folder
            self.settings.setValue("root_path", self.root_path)
            self.load_root_directory(self.root_path)

    def load_root_directory(self, path):
        self.file_model.setRootPath(path)
        self.tree_view.setRootIndex(self.file_model.index(path))

    def toggle_tree_view_size(self, logicalIndex):
        if logicalIndex != 0: return                     
        
        self.tree_view_is_minimized = not getattr(self, 'tree_view_is_minimized', False)
        self.settings.setValue("tree_view_minimized", self.tree_view_is_minimized)
        
        self.apply_tree_view_state()
        
    def apply_tree_view_state(self):
        if not hasattr(self, 'left_splitter'): return
        
        header = self.tree_view.header()
        header_height = header.height()
        if header_height <= 0: 
            header_height = 25       
            
        sizes = self.left_splitter.sizes()
        if len(sizes) < 2: return
        total_height = sum(sizes)
        
        if getattr(self, 'tree_view_is_minimized', False):
            if sizes[0] > header_height + 10:
                self.settings.setValue("tree_view_normal_height", sizes[0])
            
            self.tree_view.setMaximumHeight(header_height)
            self.left_splitter.setSizes([header_height, total_height - header_height])
        else:
            self.tree_view.setMaximumHeight(16777215) 
            normal_height = int(self.settings.value("tree_view_normal_height", 350))
            if normal_height < 50: normal_height = 350
            self.left_splitter.setSizes([normal_height, max(0, total_height - normal_height)])

    def open_settings(self):
        dialog = SettingsDialog(self.thumb_percent, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.thumb_percent = dialog.get_percent()
            self.settings.setValue("thumb_percent", self.thumb_percent)
            
            self.update_compare_slots_pixmaps()
            
            if self.current_folder:
                self.load_images(self.current_folder)

    def on_tree_clicked(self, index):
        folder_path = self.file_model.filePath(index)
        if os.path.isdir(folder_path):
            if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked():
                if getattr(self, 'backup_folder_states', None) is not None:
                    self.folder_states[self.current_folder] = self.backup_folder_states.copy()
                    self.save_folder_scores_to_db(self.current_folder)
                self.group_lora_btn.setChecked(False)
                if getattr(self, 'is_contrast_group_mode', False):
                    self.is_contrast_group_mode = False
                    self.current_contrast_group = None
                    if hasattr(self, 'contrast_group_btn'):
                        self.contrast_group_btn.setChecked(False)
            
            self.current_folder = folder_path
            self.current_lora_groups = []
            self.lora_group_order_dict = {}
            self.backup_folder_states = None
            self.reference_file = None                      
            self.load_images(folder_path)

    def refresh_current_folder(self):
        if self.current_folder and os.path.exists(self.current_folder):
            if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked():
                if getattr(self, 'backup_folder_states', None) is not None:
                    self.folder_states[self.current_folder] = self.backup_folder_states.copy()
                    self.save_folder_scores_to_db(self.current_folder)
                self.group_lora_btn.setChecked(False)
            
            self.current_lora_groups = []
            self.lora_group_order_dict = {}
            self.backup_folder_states = None
            self.reference_file = None                   
            
            if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked():
                self.toggle_freq_search(force_refresh=True)
            elif hasattr(self, 'bidirectional_btn') and self.bidirectional_btn.isChecked():
                self.toggle_bidirectional_compare()
            else:
                self.load_images(self.current_folder)
        else:
            QMessageBox.information(self, "提示", "请先在左侧选择一个有效的文件夹！")

    def load_images(self, folder_path):
        self.update_green_mark_switch_state() # --- 新增：在每次加载前校准开关可用状态 ---
        if hasattr(self, 'calc_match_btn') and self.calc_match_btn.isChecked() and self.calc_match_btn.isEnabled():
            self.compute_pink_marks()
        mode = "lora" if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked() else "normal"
        self.reference_file = self.settings.value(f"ref_{mode}_{folder_path}", None)
        if not folder_path or not os.path.exists(folder_path):
            return
            
        self._loading_session_id = getattr(self, '_loading_session_id', 0) + 1
        current_session = self._loading_session_id
        
        self.list_widget.clear()
        
        valid_extensions = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
        try:
            files = [f for f in os.listdir(folder_path) if os.path.splitext(f)[1].lower() in valid_extensions]
        except PermissionError:
            return                 

        is_contrast_mode = getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None)
        if is_contrast_mode:
            group_files = self.contrast_groups.get(folder_path, {}).get(self.current_contrast_group, {})
            files = [f for f in group_files.keys() if f in files]

        states = self.folder_states.get(folder_path, {})

        if is_contrast_mode:
            global_sorted_files = files 
            sorted_files = files 
        elif hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked() and getattr(self, 'lora_group_order_dict', None) is not None:
            green_files = [f for f in files if states.get(f, 0) > 0]
            green_files.sort(key=lambda f: states[f])
            other_files = [f for f in files if states.get(f, 0) <= 0 and states.get(f, 0) != -3]
            other_files.sort(key=lambda f: self.lora_group_order_dict.get(f, 999999))
            bottom_files = [f for f in files if states.get(f, 0) == -3]
            bottom_files.sort(key=lambda f: self.lora_group_order_dict.get(f, 999999))
            
            global_sorted_files = green_files + other_files + bottom_files
            sorted_files = global_sorted_files
        else:
            green_files = [f for f in files if states.get(f, 0) > 0]
            green_files.sort(key=lambda f: states[f])
            other_files = [f for f in files if states.get(f, 0) <= 0 and states.get(f, 0) != -3]
            other_files.sort(key=lambda f: os.path.getmtime(os.path.join(folder_path, f)), reverse=True)
            bottom_files = [f for f in files if states.get(f, 0) == -3]
            bottom_files.sort(key=lambda f: os.path.getmtime(os.path.join(folder_path, f)), reverse=True)
            
            global_sorted_files = green_files + other_files + bottom_files
            
            # --- 新增：关闭绿标时隐藏绿标图逻辑 ---
            is_green_mark_off = hasattr(self, 'green_mark_switch') and not self.green_mark_switch.isChecked() and self.green_mark_switch.isEnabled()
            if is_green_mark_off:
                sorted_files = other_files + bottom_files
            else:
                sorted_files = global_sorted_files
            # --- 新增结束 ---

        # --- 新增：全局序号映射字典，确保关闭绿标时编号不变 ---
        global_idx_map = {f: i + 1 for i, f in enumerate(global_sorted_files)}
        # --- 新增结束 ---

        max_w, max_h = 0, 0

        for index, file in enumerate(sorted_files):
            if getattr(self, '_loading_session_id', 0) != current_session:
                return

            file_path = os.path.join(folder_path, file)
            pixmap = QPixmap(file_path)
            
            if pixmap.isNull():
                continue

            target_width = int(pixmap.width() * (self.thumb_percent / 100.0))
            target_height = int(pixmap.height() * (self.thumb_percent / 100.0))
            
            scaled_pixmap = pixmap.scaled(
                target_width, 
                target_height, 
                Qt.AspectRatioMode.KeepAspectRatio, 
                Qt.TransformationMode.SmoothTransformation
            )

            max_w = max(max_w, scaled_pixmap.width())
            max_h = max(max_h, scaled_pixmap.height())

            state = states.get(file, 0)
            
            is_comp1 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file1', None))
            is_comp2 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file2', None))
            is_matched = file in getattr(self, 'matched_lora_files', set())
            
            is_comp2 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file2', None))
            is_matched = file in getattr(self, 'matched_lora_files', set())
            
            is_locked = False
            if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None):
                is_locked = self.contrast_groups.get(folder_path, {}).get(self.current_contrast_group, {}).get(file, 0) == 1
            
            if state != 0 or is_comp1 or is_comp2 or is_matched or is_locked:
                draw_pixmap = scaled_pixmap.copy()
                painter = QPainter(draw_pixmap)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                
                if is_locked:
                    font = QFont("Segoe UI Emoji", 14)              
                    painter.setFont(font)
                    fm = painter.fontMetrics()
                    t_rect = fm.boundingRect("🔒")
                    t_rect.moveTo(10, 10)         
                    
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor(0, 0, 0, 160)))        
                    bg_rect = t_rect.adjusted(-4, -4, 4, 4)
                    painter.drawRoundedRect(bg_rect, 4, 4)
                    
                    painter.setPen(QColor("#FFD700"))
                    painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, "🔒")
                
                if is_matched:
                    pen = QPen(QColor("#9C27B0"), 6)         
                    pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(3, 3, draw_pixmap.width() - 6, draw_pixmap.height() - 6)
                
                if state != 0:
                    font = QFont("Arial", 10, QFont.Weight.Bold)
                    painter.setFont(font)
                    radius = 12
                    margin = 5
                    cx = draw_pixmap.width() - radius - margin
                    cy = radius + margin
                    
                    if state > 0:
                        painter.setBrush(QBrush(QColor("#4CAF50")))
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                        
                        painter.setPen(QColor("white"))
                        text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, str(state))
                        
                    elif state == -1:
                        painter.setBrush(QBrush(QColor("#F44336")))
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                        
                        painter.setPen(QPen(QColor("white"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                        painter.drawLine(cx - radius + 6, cy, cx + radius - 6, cy)
                        
                    elif state == -2:
                        painter.setBrush(QBrush(QColor("#FFC107")))        
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                        
                        painter.setPen(QColor("white"))
                        star_font = QFont("Arial", 14)
                        painter.setFont(star_font)
                        text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                        text_rect.adjust(0, -1, 0, -1)                   
                        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "★")
                    elif state == -3:
                        painter.setBrush(QBrush(QColor("#607D8B")))        
                        painter.setPen(Qt.PenStyle.NoPen)
                        bottom_cx = draw_pixmap.width() - radius - margin
                        bottom_cy = draw_pixmap.height() - radius - margin
                        painter.drawEllipse(bottom_cx - radius, bottom_cy - radius, radius * 2, radius * 2)
                        
                        painter.setPen(QColor("white"))
                        bottom_font = QFont("Microsoft YaHei", 10, QFont.Weight.Bold)
                        painter.setFont(bottom_font)
                        text_rect = QRect(bottom_cx - radius, bottom_cy - radius, radius * 2, radius * 2)
                        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "底")
                
                if is_comp1 or is_comp2:
                    font = QFont("Arial", 11, QFont.Weight.Bold)
                    painter.setFont(font)
                    text = "图 1" if is_comp1 else "图 2"
                    if is_comp1 and is_comp2:
                        text = "图1/2"                    
                    
                    fm = painter.fontMetrics()
                    t_rect = fm.boundingRect(text)
                    t_rect.adjust(-6, -3, 6, 3)             
                    t_rect.moveTo(5, draw_pixmap.height() - t_rect.height() - 5)
                    
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor("#FF9800")))       
                    painter.drawRoundedRect(t_rect, 4, 4)
                    
                    painter.setPen(QColor("white"))
                    painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, text)

                painter.end()
                icon = QIcon(draw_pixmap)
            else:
                icon = QIcon(scaled_pixmap)
            
            # --- 修改：使用全局序号而非循环自增序号 ---
            orig_idx = global_idx_map.get(file, index + 1)
            display_name = f"NO.{orig_idx:04d}" 
            # --- 修改结束 ---
            
            if file in getattr(self, 'precise_images', {}).get(folder_path, set()):
                display_name = f"✅ {display_name}"
                
            item = QListWidgetItem(icon, display_name)
            
            item.setToolTip(file) 
            
            item.setData(Qt.ItemDataRole.UserRole, file_path)

            self.list_widget.addItem(item)
            
            QApplication.processEvents()

        if max_w > 0 and max_h > 0:
            self.list_widget.setIconSize(QSize(max_w, max_h))

    def on_item_selection_changed(self):
        if getattr(self, 'is_compare_mode', False):
            sub_active = False
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked(): sub_active = True
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked(): sub_active = True
            if hasattr(self, 'onion_button') and self.onion_button.isChecked(): sub_active = True
            
            if sub_active:
                return
            
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            self.large_image_label.clear()
            self.large_image_label.setText("请在左侧选择图片")
            if hasattr(self, 'dual_label_1'):
                self.dual_pixmap_1 = None
                self.dual_pixmap_2 = None
                self.dual_label_1.clear()
                self.dual_label_1.setText("图 1\n(点击激活并从左侧选择)")
                self.dual_label_2.clear()
                self.dual_label_2.setText("图 2\n(点击激活并从左侧选择)")
            self.scale_slider.setEnabled(False)
            self.fit_button.setEnabled(False)
            self.current_original_pixmap = None
            self.clear_recipe_panel()
            return

        item = selected_items[0]
        file_name = item.toolTip() 
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        # --- 新增：记录当前预览文件并加载便签 ---
        self.current_preview_file_path = file_path
        if hasattr(self, 'load_image_notes'):
            self.load_image_notes(file_path)
        # --- 新增结束 ---
        
        if hasattr(self, 'var_search_btn') and not self.var_search_btn.isChecked():
            if hasattr(self, 'active_var_loras'):
                self.active_var_loras.clear()

        self.update_recipe_panel(file_path)

        self.current_original_pixmap = QPixmap(file_path)
        
        if getattr(self, 'is_dual_preview_mode', False) and not self.current_original_pixmap.isNull():
            if self.dual_active_part == 1:
                self.dual_pixmap_1 = self.current_original_pixmap
            else:
                self.dual_pixmap_2 = self.current_original_pixmap

        if not self.current_original_pixmap.isNull():
            self.scale_slider.setEnabled(True)
            self.fit_button.setEnabled(True)
            
            if not getattr(self, 'is_compare_mode', False):
                if hasattr(self, 'split_compare_button'):
                    self.split_compare_button.setEnabled(False)
                if hasattr(self, 'lr_switch_button'):
                    self.lr_switch_button.setEnabled(False) 
                if hasattr(self, 'onion_button'):
                    self.onion_button.setEnabled(False)
                if hasattr(self, 'opacity_slider'):
                    self.opacity_slider.setEnabled(False)
            
            if self.fit_button.isChecked():
                self.fit_to_window_action()                
            else:
                self.scale_slider.setValue(100)                
                self.scale_image(100)
            
            self.image_display_widget.show()
            self.image_display_widget.raise_()                   
        else:
            self.large_image_label.setText("图片加载失败")
            self.image_display_widget.show()

    def scale_image(self, percent):
        self.scale_label.setText(f"{percent}%")
        
        is_sub_compare_active = False
        if getattr(self, 'is_compare_mode', False) and getattr(self, 'compare_pixmap1', None) and getattr(self, 'compare_pixmap2', None):
            if (hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked()) or\
               (hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked()) or\
               (hasattr(self, 'onion_button') and self.onion_button.isChecked()):
                is_sub_compare_active = True

        if is_sub_compare_active:
            w1 = max(1, int(self.compare_pixmap1.width() * (percent / 100.0)))
            h1 = max(1, int(self.compare_pixmap1.height() * (percent / 100.0)))
            self.scaled_compare_pixmap1 = self.compare_pixmap1.scaled(
                w1, h1, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            
            w2 = max(1, int(self.compare_pixmap2.width() * (percent / 100.0)))
            h2 = max(1, int(self.compare_pixmap2.height() * (percent / 100.0)))
            self.scaled_compare_pixmap2 = self.compare_pixmap2.scaled(
                w2, h2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            
            self.update_compare_display()
                
        else:
            if getattr(self, 'is_dual_preview_mode', False):
                if getattr(self, 'dual_pixmap_1', None) and not self.dual_pixmap_1.isNull():
                    w1 = max(1, int(self.dual_pixmap_1.width() * (percent / 100.0)))
                    h1 = max(1, int(self.dual_pixmap_1.height() * (percent / 100.0)))
                    self.dual_label_1.setPixmap(self.dual_pixmap_1.scaled(w1, h1, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                else:
                    self.dual_label_1.setText("图 1\n(点击激活并从左侧选择)")
                    
                if getattr(self, 'dual_pixmap_2', None) and not self.dual_pixmap_2.isNull():
                    w2 = max(1, int(self.dual_pixmap_2.width() * (percent / 100.0)))
                    h2 = max(1, int(self.dual_pixmap_2.height() * (percent / 100.0)))
                    self.dual_label_2.setPixmap(self.dual_pixmap_2.scaled(w2, h2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                else:
                    self.dual_label_2.setText("图 2\n(点击激活并从左侧选择)")
            elif getattr(self, 'current_original_pixmap', None) and not self.current_original_pixmap.isNull():
                new_width = max(1, int(self.current_original_pixmap.width() * (percent / 100.0)))
                new_height = max(1, int(self.current_original_pixmap.height() * (percent / 100.0)))
                scaled_pixmap = self.current_original_pixmap.scaled(
                    new_width, new_height, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.large_image_label.setPixmap(scaled_pixmap)
            else:
                self.large_image_label.clear()
                self.large_image_label.setText("请在左侧点击缩略图进行单图预览，或在右侧开启具体对比功能")

    def fit_to_window_action(self):
        if not self.fit_button.isChecked():
            return
            
        view_width = self.scroll_area.viewport().width()
        view_height = self.scroll_area.viewport().height()
        
        is_sub_compare_active = False
        if getattr(self, 'is_compare_mode', False) and getattr(self, 'compare_pixmap1', None) and getattr(self, 'compare_pixmap2', None):
            if (hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked()) or\
               (hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked()) or\
               (hasattr(self, 'onion_button') and self.onion_button.isChecked()):
                is_sub_compare_active = True

        if is_sub_compare_active:
            pix_width = self.compare_pixmap1.width()
            pix_height = self.compare_pixmap1.height()
        elif getattr(self, 'is_dual_preview_mode', False):
            w1 = self.dual_pixmap_1.width() if getattr(self, 'dual_pixmap_1', None) and not self.dual_pixmap_1.isNull() else 0
            h1 = self.dual_pixmap_1.height() if getattr(self, 'dual_pixmap_1', None) and not self.dual_pixmap_1.isNull() else 0
            w2 = self.dual_pixmap_2.width() if getattr(self, 'dual_pixmap_2', None) and not self.dual_pixmap_2.isNull() else 0
            h2 = self.dual_pixmap_2.height() if getattr(self, 'dual_pixmap_2', None) and not self.dual_pixmap_2.isNull() else 0
            
            if getattr(self, 'is_space_pressed', False):
                zoom_part = getattr(self, 'space_zoom_part', getattr(self, 'dual_active_part', 1))
                if zoom_part == 1:
                    pix_width, pix_height = w1, h1
                else:
                    pix_width, pix_height = w2, h2
            else:
                pix_width = w1 + w2 + 15          
                pix_height = max(h1, h2)
        else:
            if not getattr(self, 'current_original_pixmap', None) or self.current_original_pixmap.isNull():
                return
            pix_width = self.current_original_pixmap.width()
            pix_height = self.current_original_pixmap.height()

        if pix_width == 0 or pix_height == 0:
            return

        ratio_w = view_width / pix_width
        ratio_h = view_height / pix_height
        min_ratio = min(ratio_w, ratio_h)
        percent = max(1, min(100, int(min_ratio * 100)))
        
        self.scale_slider.setValue(percent)
        self.scale_image(percent)

    def toggle_compare_mode(self):
        self.is_compare_mode = self.compare_btn.isChecked()
        if self.is_compare_mode:
            self.large_image_label.clear()
            self.large_image_label.setText("请在右侧缩略图【右键】设置图1和图2")
            self.current_original_pixmap = None       
            self.scale_slider.setEnabled(False)
            self.fit_button.setEnabled(False)
            if hasattr(self, 'lr_switch_button'):
                self.lr_switch_button.setEnabled(False)
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'split_compare_button'):
                self.split_compare_button.setEnabled(False)
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'onion_button'):
                self.onion_button.setEnabled(False)
                self.onion_button.setChecked(False)
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(False)
            
            self.compare_slots_container.show()
            self.slot1_label.clear()
            self.slot1_label.setText("图 1")
            self.slot2_label.clear()
            self.slot2_label.setText("图 2")
            self.compare_file1 = None 
            self.compare_file2 = None 
            if hasattr(self, 'diff_text_edit'): self.diff_text_edit.clear()                 
            
            self.is_compare_maximized = False          
            self.list_widget.show()                       
        else:
            self.large_image_label.setText("请在左侧选择图片")
            self.compare_pixmap1 = None
            self.compare_pixmap2 = None
            self.compare_file1 = None 
            self.compare_file2 = None 
            if hasattr(self, 'diff_text_edit'): self.diff_text_edit.clear()                 
            self.list_widget.clearSelection()
            if hasattr(self, 'lr_switch_button'):
                self.lr_switch_button.setEnabled(False)
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'split_compare_button'):
                self.split_compare_button.setEnabled(False)
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'onion_button'):
                self.onion_button.setEnabled(False)
                self.onion_button.setChecked(False)
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(False)
            
            self.compare_slots_container.hide()
            self.is_compare_maximized = False
            self.list_widget.show()
            
        if self.current_folder and os.path.exists(self.current_folder):
            self.load_images(self.current_folder)

    def show_context_menu(self, pos):
        item = self.list_widget.itemAt(pos)
        menu = QMenu(self)
        
        if not item:
            manage_action_empty = menu.addAction("对比组管理")
            action = menu.exec(self.list_widget.mapToGlobal(pos))
        
            if not action:
                return
            if action == manage_action_empty:
                self.open_contrast_group_manager()
            return

        open_dir_action = menu.addAction("打开本地目录")
        ref_action = menu.addAction("设置参考区 (虚线分隔)")
        precise_action = None
        set_bottom_action = None
        cancel_bottom_action = None
        add_note_action = None # --- 新增变量 ---
        if item:
            add_note_action = menu.addAction("📝 添加备注便签") # --- 新增动作 ---
            is_precise = item.toolTip() in getattr(self, 'precise_images', {}).get(self.current_folder, set())
            precise_action = menu.addAction("❌ 取消精准图" if is_precise else "✅ 设为精准图")
            
            state = self.folder_states.get(self.current_folder, {}).get(item.toolTip(), 0)
            if state == -3:
                cancel_bottom_action = menu.addAction("⬆️ 取消置底")
            else:
                set_bottom_action = menu.addAction("⬇️ 置底")
        menu.addSeparator()
        selected_items = self.list_widget.selectedItems()
        
        set_best_action = None
        cancel_best_action = None          
        
        if hasattr(self, 'single_lora_btn') and self.single_lora_btn.isChecked() and item:
            file_name = item.toolTip()          
            best_dict = getattr(self, 'best_lora_images', {}).get(self.current_folder, {})
            current_loras_for_this_img = [lora for lora, best_file in best_dict.items() if best_file == file_name]
            
            set_best_action = menu.addAction("🌟 设为当前 Lora 最优图")
            
            if current_loras_for_this_img:
                cancel_text = f"❌ 取消最优图 (Lora: {', '.join(current_loras_for_this_img[:2])}{'...' if len(current_loras_for_this_img)>2 else ''})"
                cancel_best_action = menu.addAction(cancel_text)
                cancel_best_action.setData(current_loras_for_this_img)                  
        
        pose_add_action = None
        pose_remove_action = None
        if selected_items:
            pose_add_action = menu.addAction("⭐ 设为姿势 (跨文件夹全局共享)")
            pose_remove_action = menu.addAction("取消姿势")
            menu.addSeparator()
            
        add_action, overwrite_action, new_group_action, default_group_action = None, None, None, None
        if selected_items:
            default_group_action = menu.addAction("默认对比组")          
            overwrite_action = menu.addAction("覆盖到对比组")
            add_action = menu.addAction("添加到对比组")
            new_group_action = menu.addAction("新建对比组")
            
        remove_group_action = None
        lock_action = None
        unlock_action = None
        if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None) and item:
            menu.addSeparator()
            is_locked = self.contrast_groups.get(self.current_folder, {}).get(self.current_contrast_group, {}).get(item.toolTip(), 0) == 1
            if is_locked:
                unlock_action = menu.addAction("解锁")
            else:
                lock_action = menu.addAction("锁定 (防止覆盖/删除)")
            remove_group_action = menu.addAction("从对比组移除")
            
        manage_action = menu.addAction("对比组管理")
        
        action1 = None
        action2 = None
        if getattr(self, 'is_compare_mode', False):
            menu.addSeparator() 
            action1 = menu.addAction("设置为图 1 (左侧)")
            action2 = menu.addAction("设置为图 2 (右侧)")
            
        action = menu.exec(self.list_widget.mapToGlobal(pos))
        
        if not action:
            return
            
        # --- 新增：处理添加便签 ---
        if add_note_action and action == add_note_action:
            self.add_image_note(item)
            return
        # --- 新增结束 ---
            
        if cancel_best_action and action == cancel_best_action:
            if hasattr(self, 'best_lora_images') and self.current_folder in self.best_lora_images:
                loras_to_cancel = action.data()                
                if loras_to_cancel:
                    canceled_count = 0
                    cursor = self.db_conn.cursor() if hasattr(self, 'db_conn') else None
                    for lora in loras_to_cancel:
                        if lora in self.best_lora_images[self.current_folder]:
                            del self.best_lora_images[self.current_folder][lora]
                            if cursor:
                                cursor.execute('DELETE FROM best_lora_images WHERE folder_path = ? AND lora_name = ?', (self.current_folder, lora))
                            canceled_count += 1
                    
                    if canceled_count > 0:
                        if cursor:
                            self.db_conn.commit()
                        QMessageBox.information(self, "成功", f"已成功取消该图片的 {canceled_count} 项最优图设置！")
                        self.list_widget.viewport().update()
            return
            
        if set_best_action and action == set_best_action:
            if not hasattr(self, 'best_lora_images'):
                self.best_lora_images = {}
            if self.current_folder not in self.best_lora_images:
                self.best_lora_images[self.current_folder] = {}
                
            selected_loras = getattr(self, 'single_lora_list', None)
            if selected_loras and selected_loras.selectedItems():
                current_lora = selected_loras.selectedItems()[0].text()
                file_name = item.toolTip()
                self.best_lora_images[self.current_folder][current_lora] = file_name
                
                if hasattr(self, 'db_conn'):
                    cursor = self.db_conn.cursor()
                    cursor.execute('REPLACE INTO best_lora_images (folder_path, lora_name, file_name) VALUES (?, ?, ?)', (self.current_folder, current_lora, file_name))
                    self.db_conn.commit()
                    
                QMessageBox.information(self, "成功", f"已将该图片设为 Lora【{current_lora}】的最优图！")
                self.list_widget.viewport().update()
            return
        
        if action == open_dir_action:
            self.open_local_directory(item)
        elif action == ref_action:
            self.set_reference_area(item)
        elif action == precise_action:
            self.toggle_precise_image(item)
        elif action == set_bottom_action:
            states = self.folder_states.setdefault(self.current_folder, {})
            backup = getattr(self, 'backup_folder_states', None)
            for i in selected_items:
                fname = i.toolTip()
                curr_state = states.get(fname, 0)
                if curr_state > 0:
                    self._remove_sequence_number(states, curr_state)
                states[fname] = -3
                
                if backup is not None:
                    b_state = backup.get(fname, 0)
                    if b_state > 0:
                        self._remove_sequence_number(backup, b_state)
                    backup[fname] = -3
                    
            self.save_folder_scores_to_db(self.current_folder)
            self.load_images(self.current_folder)
            
        elif action == cancel_bottom_action:
            states = self.folder_states.setdefault(self.current_folder, {})
            backup = getattr(self, 'backup_folder_states', None)
            for i in selected_items:
                fname = i.toolTip()
                if states.get(fname, 0) == -3:
                    del states[fname]
                if backup is not None and backup.get(fname, 0) == -3:
                    del backup[fname]
            self.save_folder_scores_to_db(self.current_folder)
            self.load_images(self.current_folder)
        elif getattr(self, 'is_compare_mode', False) and action == action1:
            self.set_compare_image(item, 1)
        elif getattr(self, 'is_compare_mode', False) and action == action2:
            self.set_compare_image(item, 2)
        elif action == pose_add_action:
            for i in selected_items:
                fp = os.path.normpath(os.path.join(self.current_folder, i.toolTip()))
                self.add_global_pose(fp)
            if hasattr(self, 'pose_win') and self.pose_win.isVisible():
                self.pose_win.load_poses()                       
        elif action == pose_remove_action:
            for i in selected_items:
                fp = os.path.normpath(os.path.join(self.current_folder, i.toolTip()))
                self.remove_global_pose(fp)
            if hasattr(self, 'pose_win') and self.pose_win.isVisible():
                self.pose_win.load_poses()
        elif selected_items and action == default_group_action:
            self.overwrite_to_contrast_group([i.toolTip() for i in selected_items], force_group="默认对比组")
        elif selected_items and action == new_group_action:
            self.create_new_contrast_group([i.toolTip() for i in selected_items])
        elif selected_items and action == add_action:
            self.add_to_contrast_group([i.toolTip() for i in selected_items])
        elif selected_items and action == overwrite_action:
            self.overwrite_to_contrast_group([i.toolTip() for i in selected_items])
        elif action == lock_action:
            targets = [i.toolTip() for i in selected_items] if item in selected_items else [item.toolTip()]
            for fname in targets:
                self.toggle_item_lock(fname, 1, refresh=False)
            self.load_images(self.current_folder)
        elif action == unlock_action:
            targets = [i.toolTip() for i in selected_items] if item in selected_items else [item.toolTip()]
            for fname in targets:
                self.toggle_item_lock(fname, 0, refresh=False)
            self.load_images(self.current_folder)
        elif action == remove_group_action:
            targets = [i.toolTip() for i in selected_items] if item in selected_items else [item.toolTip()]
            for fname in targets:
                self.remove_from_contrast_group(fname, refresh=False)
            self.load_images(self.current_folder)
        elif action == manage_action:
            self.open_contrast_group_manager()

    def open_local_directory(self, item):
        file_name = item.toolTip()
        if not self.current_folder or not file_name:
            return

        file_path = os.path.join(self.current_folder, file_name)
        file_path = os.path.normpath(file_path)                            

        try:
            if sys.platform == 'win32':
                subprocess.Popen(f'explorer /select,"{file_path}"')
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', '-R', file_path])
            else:
                import webbrowser
                webbrowser.open('file://' + self.current_folder)
        except Exception as e:
            QMessageBox.warning(self, "错误", f"无法打开本地目录: {str(e)}")

    def set_reference_area(self, item):
        if not item: return
        file_name = item.toolTip()
        
        if getattr(self, 'reference_file', None) == file_name:
            self.reference_file = None
        else:
            self.reference_file = file_name
            
        mode = "lora" if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked() else "normal"
        if getattr(self, 'reference_file', None):
            self.settings.setValue(f"ref_{mode}_{self.current_folder}", self.reference_file)
        else:
            self.settings.remove(f"ref_{mode}_{self.current_folder}")
        
        self.list_widget.viewport().update()

    def toggle_precise_image(self, item):
        if not item or not hasattr(self, 'db_conn'): return
        file_name = item.toolTip()
        folder_set = self.precise_images.setdefault(self.current_folder, set())
        
        is_precise = file_name in folder_set
        cursor = self.db_conn.cursor()
        
        if is_precise:
            folder_set.remove(file_name)
            cursor.execute('DELETE FROM precise_images WHERE folder_path = ? AND file_name = ?', (self.current_folder, file_name))
        else:
            folder_set.add(file_name)
            cursor.execute('INSERT OR IGNORE INTO precise_images (folder_path, file_name) VALUES (?, ?)', (self.current_folder, file_name))
            
        self.db_conn.commit()
        
        current_text = item.text().replace("✅ ", "")
        if not is_precise:
            item.setText(f"✅ {current_text}")
        else:
            item.setText(current_text)

    def clear_recipe_panel(self):
        while self.recipe_layout.count():
            child = self.recipe_layout.takeAt(0)
            w = child.widget()                                             
            if w:
                w.hide()          
                w.setParent(None) 
                w.deleteLater()                                              
            elif child.spacerItem():
                pass              

    def on_show_only_lora_changed(self, state):
        self.settings.setValue("show_only_lora", self.show_only_lora_checkbox.isChecked())
        if hasattr(self, 'screenshot_btn'):
            is_checked = self.show_only_lora_checkbox.isChecked()
            self.screenshot_btn.setVisible(is_checked)
            self.var_search_btn.setVisible(is_checked)
            if hasattr(self, 'freq_search_btn'): self.freq_search_btn.setVisible(is_checked)
            if hasattr(self, 'bidirectional_btn'): self.bidirectional_btn.setVisible(is_checked)
            
            if not is_checked:
                if self.var_search_btn.isChecked():
                    self.var_search_btn.setChecked(False)
                    self.toggle_var_search()
                if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked():
                    self.freq_search_btn.setChecked(False)
                    self.toggle_freq_search()
                if hasattr(self, 'bidirectional_btn') and self.bidirectional_btn.isChecked():
                    self.bidirectional_btn.setChecked(False)
                    self.toggle_bidirectional_compare()
            elif not self.var_search_btn.isChecked():
                self.prev_var_btn.setVisible(False)
                self.next_var_btn.setVisible(False)
                
        if self.list_widget.selectedItems():
            item = self.list_widget.selectedItems()[0]
            file_path = item.data(Qt.ItemDataRole.UserRole)
            self.update_recipe_panel(file_path)
        else:
            self.clear_recipe_panel()

    def copy_image_parameters(self):
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "提示", "请先在右侧图库中选择一张图片！")
            return
            
        item = selected_items[0]
        file_name = item.toolTip()
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        if not os.path.exists(file_path):
            return
            
        reader = QImageReader(file_path)
        keys = reader.textKeys()
        
        if "parameters" in keys:
            params_text = reader.text("parameters")
            QApplication.clipboard().setText(params_text)
            QMessageBox.information(self, "成功", "已将该图片的全部参数配置复制到剪贴板！\n可直接前往 WebUI / ComfyUI 进行粘贴解析。")
        else:
            all_text = ""
            for key in keys:
                all_text += f"[{key}]\n{reader.text(key)}\n\n"
            
            if all_text.strip():
                QApplication.clipboard().setText(all_text.strip())
                QMessageBox.information(self, "成功", "已将该图片的全部参数配置复制到剪贴板！")
            else:
                QMessageBox.warning(self, "提示", "未检测到该图片的生成配方参数。")

    def copy_image_seed(self):
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "提示", "请先在右侧图库中选择一张图片！")
            return
            
        item = selected_items[0]
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        if not file_path or not os.path.exists(file_path):
            return
            
        seed = self._get_image_seed(file_path)
        if seed and seed != "Unknown":
            QApplication.clipboard().setText(seed)
            QMessageBox.information(self, "成功", f"已将种子号 [{seed}] 复制到剪贴板！")
        else:
            QMessageBox.warning(self, "提示", "未检测到该图片的种子号 (Seed) 信息。")

    def create_lora_screenshot(self):
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "提示", "请先在右侧图库中选择一张图片！")
            return
            
        item = selected_items[0]
        file_name = item.toolTip()
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        if not os.path.exists(file_path): return
            
        loras = self._get_image_loras(file_path)
        if not loras:
            QMessageBox.warning(self, "提示", "未在当前图片中检测到 Lora 参数，无法推演。")
            return
            
        if hasattr(self, 'lora_screenshot_win') and self.lora_screenshot_win.isVisible():
            win = self.lora_screenshot_win
            layout = win.columns_layout
            if layout.count() > 0:
                last_widget = layout.itemAt(layout.count() - 1).widget()
                if last_widget:
                    last_loras = [(l[0], l[1]) for l in last_widget.loras]
                    
                    dict_new = {n: w for n, w in loras}
                    dict_last = {n: w for n, w in last_loras}
                    
                    if set(dict_new.keys()) != set(dict_last.keys()):
                        QMessageBox.warning(self, "被拒绝", "所选图片的 Lora 组成与当前推演树不一致（数量或名称不同），无法自动追加！\n请选择同系列的图片，或者关闭当前推演面板后重新截图以开启新纪元。")
                        return
                        
                    is_changed = False
                    for n in dict_new:
                        w1 = dict_new[n]
                        w2 = dict_last[n]
                        try:
                            if float(w1) != float(w2): is_changed = True
                        except:
                            if str(w1).strip() != str(w2).strip(): is_changed = True
                            
                    if not is_changed:
                        QMessageBox.information(self, "提示", "所选图片的 Lora 参数与最右侧节点完全一致，没有发生突变，无需新增推演节点。")
                        return
                        
                    new_loras_ordered = [(l[0], dict_new[l[0]]) for l in last_loras]
                    
                    win.add_column(new_loras_ordered, prev_loras=last_loras)
                    
                    win.raise_()
                    win.activateWindow()
                    return

        self.lora_screenshot_win = LoraScreenshotWindow(self, loras, None)
        self.lora_screenshot_win.show()

    def toggle_var_search(self):
        if hasattr(self, 'bidirectional_btn') and self.bidirectional_btn.isChecked():
            self.bidirectional_btn.setChecked(False)
            
        if not self.var_search_btn.isChecked():
            self.matched_lora_files.clear()
            self.var_matched_list = []
            self.prev_var_btn.setVisible(False)
            self.next_var_btn.setVisible(False)
            
            if hasattr(self, 'active_var_loras'):
                self.active_var_loras.clear()
            
            self.load_images(self.current_folder)
            
            if self.list_widget.selectedItems():
                item = self.list_widget.selectedItems()[0]
                file_path = item.data(Qt.ItemDataRole.UserRole)
                self.update_recipe_panel(file_path)
            
            return

        if not getattr(self, 'active_var_loras', None):
            QMessageBox.warning(self, "提示", "请先在下方的 Lora 列表中双击右侧的方块 ⬜，至少指定一个 Lora 为变量 (🔄)！")
            self.var_search_btn.setChecked(False)
            return

        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "提示", "请先在右侧选择一张图片作为检索变量的基准！")
            self.var_search_btn.setChecked(False)
            return

        item = selected_items[0]
        base_file = item.toolTip()
        base_path = item.data(Qt.ItemDataRole.UserRole)
        base_loras = self._get_image_loras(base_path)
        base_dict = {n: w for n, w in base_loras}

        self.matched_lora_files.clear()
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_exts]

        for file in files:
            if file == base_file:
                self.matched_lora_files.add(file)
                continue

            path = os.path.join(self.current_folder, file)
            img_loras = self._get_image_loras(path)
            img_dict = {n: w for n, w in img_loras}

            if set(img_dict.keys()) != set(base_dict.keys()):
                continue

            is_match = True
            for n in base_dict:
                try:
                    w_base = float(base_dict[n])
                    w_img = float(img_dict[n])
                    is_diff = (w_base != w_img)
                except:
                    is_diff = (str(base_dict[n]).strip() != str(img_dict[n]).strip())

                if n in self.active_var_loras:
                    if not is_diff:
                        is_match = False
                        break
                else:
                    if is_diff:
                        is_match = False
                        break

            if is_match:
                self.matched_lora_files.add(file)

        if len(self.matched_lora_files) <= 1:
            QMessageBox.information(self, "提示", "未在当前文件夹找到符合该控制变量条件的其它突变图片。")
            self.var_search_btn.setChecked(False)
            self.matched_lora_files.clear()
            self.prev_var_btn.setVisible(False)
            self.next_var_btn.setVisible(False)
            self.load_images(self.current_folder)
            return

        self.var_matched_list = []
        for i in range(self.list_widget.count()):
            f = self.list_widget.item(i).toolTip()
            if f in self.matched_lora_files:
                self.var_matched_list.append(f)

        self.current_var_idx = -1

        self.prev_var_btn.setVisible(True)
        self.next_var_btn.setVisible(True)
        
        self.load_images(self.current_folder)

    def on_prev_var_match(self):
        if getattr(self, 'var_matched_list', None):
            if self.current_var_idx == -1:
                self.current_var_idx = len(self.var_matched_list) - 1
            else:
                self.current_var_idx = (self.current_var_idx - 1) % len(self.var_matched_list)
            self.highlight_var_match()

    def on_next_var_match(self):
        if getattr(self, 'var_matched_list', None):
            if self.current_var_idx == -1:
                self.current_var_idx = 0
            else:
                self.current_var_idx = (self.current_var_idx + 1) % len(self.var_matched_list)
            self.highlight_var_match()

    def highlight_var_match(self):
        target_file = self.var_matched_list[self.current_var_idx]
        
        self.list_widget.clearSelection()
        
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.toolTip() == target_file:
                self.list_widget.setCurrentItem(item)
                item.setSelected(True)                        
                self.list_widget.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
                break

    def on_var_toggled(self, lora_name, is_active):
        if not hasattr(self, 'active_var_loras'):
            self.active_var_loras = set()
        if is_active:
            self.active_var_loras.add(lora_name)
        else:
            self.active_var_loras.discard(lora_name)
            
        if hasattr(self, 'var_search_btn') and self.var_search_btn.isChecked():
            self.toggle_var_search()

    def natural_sort_key(self, s):
        import re
        return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]

    def toggle_freq_search(self, *args, force_refresh=False):
        self.update_green_mark_switch_state() # --- 新增：及时将开关置灰 ---
        if hasattr(self, 'bidirectional_btn') and self.bidirectional_btn.isChecked():
            self.bidirectional_btn.setChecked(False)
            
        if not getattr(self, 'freq_search_btn', None) or not self.freq_search_btn.isChecked():
            self.load_images(self.current_folder)
            return

        if not force_refresh:
            selected_items = self.list_widget.selectedItems()
            if not selected_items:
                QMessageBox.warning(self, "提示", "请先在右侧选择一张图片作为同频检索的基准！")
                self.freq_search_btn.setChecked(False)
                return
            item = selected_items[0]
            self.freq_base_file = item.toolTip()
            self.freq_base_path = item.data(Qt.ItemDataRole.UserRole)
            
            saved_val = self.settings.value(f"freq_order_{self.current_folder}", "")
            self.freq_search_custom_order = []
            if isinstance(saved_val, str) and saved_val.strip():
                try:
                    self.freq_search_custom_order = json.loads(saved_val)
                except:
                    pass
            elif isinstance(saved_val, list):
                self.freq_search_custom_order = [str(x) for x in saved_val]

        if not hasattr(self, 'freq_base_path') or not self.freq_base_path:
            self.freq_search_btn.setChecked(False)
            return

        base_file = self.freq_base_file
        base_path = self.freq_base_path
        
        base_loras = self._get_image_loras(base_path)
        base_lora_names = {n for n, w in base_loras}

        if not base_lora_names:
            QMessageBox.warning(self, "提示", "所选图片没有包含任何 Lora 信息，无法进行同频检索！")
            self.freq_search_btn.setChecked(False)
            return

        if hasattr(self, 'var_search_btn') and self.var_search_btn.isChecked():
            self.var_search_btn.setChecked(False)
            self.toggle_var_search()

        states = self.folder_states.get(self.current_folder, {})
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
        all_files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_exts]
        all_files.sort(key=self.natural_sort_key)
        
        # === 新增：计算常规模式下全局准确的 NO 编号 ===
        green_files = [f for f in all_files if states.get(f, 0) > 0]
        green_files.sort(key=lambda f: states[f])
        other_files = [f for f in all_files if states.get(f, 0) <= 0 and states.get(f, 0) != -3]
        other_files.sort(key=lambda f: os.path.getmtime(os.path.join(self.current_folder, f)), reverse=True)
        bottom_files = [f for f in all_files if states.get(f, 0) == -3]
        bottom_files.sort(key=lambda f: os.path.getmtime(os.path.join(self.current_folder, f)), reverse=True)
        global_sorted = green_files + other_files + bottom_files
        global_idx_map = {f: i+1 for i, f in enumerate(global_sorted)}
        
        # === 记忆排序重组 ===
        if getattr(self, 'freq_search_custom_order', None):
            order_dict = {f: i for i, f in enumerate(self.freq_search_custom_order)}
            all_files.sort(key=lambda f: order_dict.get(f, 999999))
        
        file_loras = {}
        for f in all_files:
            path = os.path.join(self.current_folder, f)
            file_loras[f] = {n for n, w in self._get_image_loras(path)}

        self.list_widget.clear()

        # 把添加函数抽离出来，因为原代码嵌套了 group_idx 容易混淆
        def add_items(files, label, g_idx):
            if not files: return
            sep = QListWidgetItem(label)
            sep.setFlags(Qt.ItemFlag.NoItemFlags)
            sep.setSizeHint(QSize(self.list_widget.width() - 40, 40))
            sep.setBackground(QBrush(QColor(0, 0, 0, 120)))
            sep.setForeground(QBrush(QColor(255, 255, 255)))
            sep.setData(Qt.ItemDataRole.UserRole + 5, g_idx)         
            sep.setData(Qt.ItemDataRole.UserRole + 6, True)                
            sep.setFont(QFont("Arial", 11, QFont.Weight.Bold))
            self.list_widget.addItem(sep)
            
            for f in files:
                orig_idx = global_idx_map.get(f, 0)
                
                item = QListWidgetItem()
                item.setToolTip(f)
                
                is_base_image = (f == base_file)
                
                is_precise = f in getattr(self, 'precise_images', {}).get(self.current_folder, set())
                prefix = "✅ " if is_precise else ""
                
                # 统一填充四位编号对齐常规视图，比如 NO.0015
                if is_base_image:
                    item.setText(f"🟢 {prefix}NO.{orig_idx:04d}")
                else:
                    item.setText(f"{prefix}NO.{orig_idx:04d}")
                    
                item.setData(Qt.ItemDataRole.UserRole + 5, g_idx)
                
                path = os.path.join(self.current_folder, f)
                item.setData(Qt.ItemDataRole.UserRole, path)
                reader = QImageReader(path)
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid():
                    reader.setScaledSize(size.scaled(200, 200, Qt.AspectRatioMode.KeepAspectRatio))
                    img = reader.read()
                    if not img.isNull():
                        pixmap = QPixmap.fromImage(img)
                        
                        state = states.get(f, 0)
                        if is_base_image or state > 0:
                            painter = QPainter(pixmap)
                            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                            
                            if is_base_image:
                                painter.setPen(QPen(QColor("#4CAF50"), 12))
                                painter.setBrush(Qt.BrushStyle.NoBrush)           
                                painter.drawRect(0, 0, pixmap.width(), pixmap.height())
                                
                            if state > 0:
                                font = QFont("Arial", 10, QFont.Weight.Bold)
                                painter.setFont(font)
                                radius = 12
                                margin = 5
                                cx = pixmap.width() - radius - margin
                                cy = radius + margin
                                
                                painter.setBrush(QBrush(QColor("#4CAF50")))
                                painter.setPen(Qt.PenStyle.NoPen)
                                painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                                
                                painter.setPen(QColor("white"))
                                text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                                painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, str(state))
                                
                            painter.end()
                        
                        item.setIcon(QIcon(pixmap))
                self.list_widget.addItem(item)

        group_idx = 0
        
        # === 核心修复1：剥离核心构成组 (sg1) ===
        # 原代码将 sg1 放进 for 循环会导致它生成无数个重复块，致使 `list_widget` 出现不可见的幽灵节点，从而导致排序记忆彻底崩溃！
        sg1 = [f for f in all_files if file_loras[f] == base_lora_names]
        if sg1:
            add_items(sg1, f"✨ 核心构成: {' + '.join(sorted(list(base_lora_names)))}", group_idx)
            
            gap = QListWidgetItem("")
            gap.setFlags(Qt.ItemFlag.NoItemFlags)
            gap.setData(Qt.ItemDataRole.UserRole + 7, True)            
            gap.setSizeHint(QSize(self.list_widget.width() - 30, 80))
            self.list_widget.addItem(gap)
            group_idx += 1

        # === 核心修复2：固定 Lora 的遍历顺序 ===
        # 原代码 for target_lora in base_lora_names 采用 set 集合遍历，字典底层每次重启 Hash 不同，导致分组顺序不固定。
        for target_lora in sorted(list(base_lora_names)):
            sg2 = [f for f in all_files if len(file_loras[f]) == 2 and target_lora in file_loras[f] and file_loras[f] != base_lora_names]
            sg3 = [f for f in all_files if file_loras[f] == {target_lora}]
            
            if sg2 or sg3:
                add_items(sg2, f"🔄 变量构成: {target_lora} + 1个其他单一Lora", group_idx)
                add_items(sg3, f"✅ 绝对纯净: 单独仅含 {target_lora}", group_idx)

                gap = QListWidgetItem("")
                gap.setFlags(Qt.ItemFlag.NoItemFlags)
                gap.setData(Qt.ItemDataRole.UserRole + 7, True)            
                gap.setSizeHint(QSize(self.list_widget.width() - 30, 80))
                self.list_widget.addItem(gap)
                
                group_idx += 1

    def save_freq_order_from_ui(self):
        """只提取UI上的相对顺序，不干扰其他未显示文件的全局排名进行记忆保存"""
        visible_files = []
        vis_seen = set()
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            f = item.toolTip()
            # 过滤掉标题和空隙，并去重防抖（防止 UI 层面的幽灵元素触发越界）
            if f and not item.data(Qt.ItemDataRole.UserRole + 6) and not item.data(Qt.ItemDataRole.UserRole + 7):
                if f not in vis_seen:
                    vis_seen.add(f)
                    visible_files.append(f)
                
        saved_val = self.settings.value(f"freq_order_{self.current_folder}", "")
        all_order = []
        if isinstance(saved_val, str) and saved_val.strip():
            try:
                all_order = json.loads(saved_val)
            except: pass
        elif isinstance(saved_val, list):
            all_order = [str(x) for x in saved_val]
            
        # 1. 净化历史记录，去除因之前的重复渲染 Bug 残留在本地设置中的多余同名项
        clean_order = []
        history_seen = set()
        for f in all_order:
            if f not in history_seen:
                history_seen.add(f)
                clean_order.append(f)
                
        # 2. 提取当前 UI 中已经在历史记录中的文件，精确找出它们占据的历史坑位索引
        intersect_indices = [i for i, f in enumerate(clean_order) if f in vis_seen]
        
        new_order = list(clean_order)
        
        # 3. 将 UI 中的文件按新顺序填回（绝无越界可能）
        vis_ptr = 0
        for f in visible_files:
            if f in history_seen:
                # 填入旧历史留下的坑位区间内
                new_order[intersect_indices[vis_ptr]] = f
                vis_ptr += 1
            else:
                # 全新加入的图片直接追加到队列末尾
                new_order.append(f)
                
        self.freq_search_custom_order = new_order
        self.settings.setValue(f"freq_order_{self.current_folder}", json.dumps(self.freq_search_custom_order))
        self.settings.sync() # 强制立刻落盘写入

    def toggle_bidirectional_compare(self):
        self.update_green_mark_switch_state() # --- 新增：及时将开关置灰 ---
        if not getattr(self, 'bidirectional_btn', None) or not self.bidirectional_btn.isChecked():
            self.load_images(self.current_folder)
            return

        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "提示", "请先在右侧选择一张图片作为双向对比的基准！")
            self.bidirectional_btn.setChecked(False)
            return

        item = selected_items[0]
        base_file = item.toolTip()
        base_path = item.data(Qt.ItemDataRole.UserRole)
        
        base_loras = self._get_image_loras(base_path)
        base_lora_names = {n for n, w in base_loras}

        if not base_lora_names:
            QMessageBox.warning(self, "提示", "所选图片没有包含任何 Lora 信息，无法进行双向对比！")
            self.bidirectional_btn.setChecked(False)
            return

        if hasattr(self, 'var_search_btn') and self.var_search_btn.isChecked():
            self.var_search_btn.setChecked(False)
            self.toggle_var_search()
        if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked():
            self.freq_search_btn.setChecked(False)
            self.toggle_freq_search()

        states = self.folder_states.get(self.current_folder, {})
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
        all_files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_exts]
        all_files.sort(key=self.natural_sort_key)
        
        green_files = [f for f in all_files if states.get(f, 0) > 0]
        green_files.sort(key=lambda f: states[f])
        other_files = [f for f in all_files if states.get(f, 0) <= 0 and states.get(f, 0) != -3]
        other_files.sort(key=lambda f: os.path.getmtime(os.path.join(self.current_folder, f)), reverse=True)
        bottom_files = [f for f in all_files if states.get(f, 0) == -3]
        bottom_files.sort(key=lambda f: os.path.getmtime(os.path.join(self.current_folder, f)), reverse=True)
        global_sorted = green_files + other_files + bottom_files
        global_idx_map = {f: i+1 for i, f in enumerate(global_sorted)}
        
        matched_files = []
        file_loras = {}
        for f in all_files:
            path = os.path.join(self.current_folder, f)
            loras = self._get_image_loras(path)
            lora_names = {n for n, w in loras}
            if lora_names == base_lora_names:
                matched_files.append(f)
                file_loras[f] = {n: w for n, w in loras}
                
        self.list_widget.clear()
        group_idx = 0
        
        def add_bidir_items(files, label, g_idx):
            if not files: return
            sep = QListWidgetItem(label)
            sep.setFlags(Qt.ItemFlag.NoItemFlags)
            sep.setSizeHint(QSize(self.list_widget.width() - 40, 40))
            sep.setBackground(QBrush(QColor(0, 0, 0, 120)))
            sep.setForeground(QBrush(QColor(255, 255, 255)))
            sep.setData(Qt.ItemDataRole.UserRole + 5, g_idx)         
            sep.setData(Qt.ItemDataRole.UserRole + 6, True)                
            sep.setFont(QFont("Arial", 11, QFont.Weight.Bold))
            self.list_widget.addItem(sep)
            
            for f in files:
                item = QListWidgetItem()
                item.setToolTip(f)
                
                is_base_image = (f == base_file)
                is_precise = f in getattr(self, 'precise_images', {}).get(self.current_folder, set())
                prefix = "✅ " if is_precise else ""
                
                orig_idx = global_idx_map.get(f, 0)
                
                if is_base_image:
                    item.setText(f"🟢 {prefix}NO.{orig_idx:04d}")
                else:
                    item.setText(f"{prefix}NO.{orig_idx:04d}")
                    
                item.setData(Qt.ItemDataRole.UserRole + 5, g_idx)
                
                path = os.path.join(self.current_folder, f)
                item.setData(Qt.ItemDataRole.UserRole, path)
                reader = QImageReader(path)
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid():
                    reader.setScaledSize(size.scaled(200, 200, Qt.AspectRatioMode.KeepAspectRatio))
                    img = reader.read()
                    if not img.isNull():
                        pixmap = QPixmap.fromImage(img)
                        state = states.get(f, 0)
                        if is_base_image or state > 0:
                            painter = QPainter(pixmap)
                            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                            if is_base_image:
                                painter.setPen(QPen(QColor("#4CAF50"), 12))
                                painter.setBrush(Qt.BrushStyle.NoBrush)           
                                painter.drawRect(0, 0, pixmap.width(), pixmap.height())
                            if state > 0:
                                font = QFont("Arial", 10, QFont.Weight.Bold)
                                painter.setFont(font)
                                radius = 12
                                margin = 5
                                cx = pixmap.width() - radius - margin
                                cy = radius + margin
                                painter.setBrush(QBrush(QColor("#4CAF50")))
                                painter.setPen(Qt.PenStyle.NoPen)
                                painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                                painter.setPen(QColor("white"))
                                text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                                painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, str(state))
                            painter.end()
                        item.setIcon(QIcon(pixmap))
                self.list_widget.addItem(item)

        # === 新增预扫描：检查当前基准图是否被包含在任何有效对比组中 ===
        base_is_included = False
        if base_file in file_loras:
            for target_lora in base_lora_names:
                base_w = file_loras[base_file].get(target_lora)
                group_files = [f for f in matched_files if file_loras[f].get(target_lora) == base_w]
                if len(group_files) >= 2:
                    base_is_included = True
                    break

        # 如果没有在任何组中形成对比（即全部都被过滤了），则将其单独展示在最前面
        if not base_is_included:
            add_bidir_items([base_file], "🟢 当前基准图 (无其他对比项)", group_idx)
            gap = QListWidgetItem("")
            gap.setFlags(Qt.ItemFlag.NoItemFlags)
            gap.setData(Qt.ItemDataRole.UserRole + 7, True)            
            gap.setSizeHint(QSize(self.list_widget.width() - 30, 80))
            self.list_widget.addItem(gap)
            group_idx += 1

        for target_lora in sorted(list(base_lora_names)):
            weights = set()
            for f in matched_files:
                weights.add(file_loras[f][target_lora])
                
            def weight_sort_key(w):
                try: return float(w)
                except: return w
            sorted_weights = sorted(list(weights), key=weight_sort_key)
            
            for w in sorted_weights:
                group_files = [f for f in matched_files if file_loras[f][target_lora] == w]
                
                if len(group_files) < 2:
                    continue
                
                def inner_sort_key(f):
                    res = []
                    for ln in sorted(list(base_lora_names)):
                        if ln != target_lora:
                            try: res.append(float(file_loras[f][ln]))
                            except: res.append(file_loras[f][ln])
                    return tuple(res)
                group_files.sort(key=inner_sort_key)
                
                add_bidir_items(group_files, f"⭐ {target_lora} 固定为: {w}", group_idx)
                
                gap = QListWidgetItem("")
                gap.setFlags(Qt.ItemFlag.NoItemFlags)
                gap.setData(Qt.ItemDataRole.UserRole + 7, True)            
                gap.setSizeHint(QSize(self.list_widget.width() - 30, 80))
                self.list_widget.addItem(gap)
                
                group_idx += 1

    def on_lora_double_clicked(self, lora_name):
        if not lora_name: return
        file_path, _ = QFileDialog.getOpenFileName(
            self, f"为 Lora [{lora_name}] 选择缩略图", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if file_path:
            self.save_lora_thumb_to_db(lora_name, file_path)
            if self.list_widget.selectedItems():
                item = self.list_widget.selectedItems()[0]
                file_name = item.toolTip() 
                full_path = os.path.join(self.current_folder, file_name)
                self.update_recipe_panel(full_path)

    def save_lora_thumb_to_db(self, lora_name, thumb_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('REPLACE INTO lora_thumbs (lora_name, thumb_path) VALUES (?, ?)', (lora_name, thumb_path))
        self.db_conn.commit()

    def get_lora_thumb_from_db(self, lora_name):
        if not hasattr(self, 'db_conn'): return None
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT thumb_path FROM lora_thumbs WHERE lora_name = ?', (lora_name,))
        row = cursor.fetchone()
        return row[0] if row else None

    def _extract_image_params_for_diff(self, file_path):
        reader = QImageReader(file_path)
        keys = reader.textKeys()
        pos, neg = "", ""
        lora_list = []
        
        if "parameters" in keys:
            raw_text = reader.text("parameters").strip()
            neg_marker = "Negative prompt:"
            steps_match = re.search(r'\bSteps:\s*\d+', raw_text)
            steps_idx = steps_match.start() if steps_match else -1
            neg_idx = raw_text.find(neg_marker)
            
            if steps_idx != -1 and neg_idx != -1 and steps_idx < neg_idx:
                steps_match = re.search(r'\bSteps:\s*\d+', raw_text[neg_idx:])
                steps_idx = neg_idx + steps_match.start() if steps_match else -1

            if neg_idx != -1 and steps_idx != -1:
                pos = raw_text[:neg_idx].strip()
                neg = raw_text[neg_idx + len(neg_marker):steps_idx].strip()
                other = raw_text[steps_idx:].strip()
            elif neg_idx != -1 and steps_idx == -1:
                pos = raw_text[:neg_idx].strip()
                neg = raw_text[neg_idx + len(neg_marker):].strip()
                other = ""
            elif neg_idx == -1 and steps_idx != -1:
                pos = raw_text[:steps_idx].strip()
                other = raw_text[steps_idx:].strip()
            else:
                pos = raw_text
                other = ""
                
            if pos.endswith(','): pos = pos[:-1].strip()
            if neg.endswith(','): neg = neg[:-1].strip()
            
            lora_dict = {}
            for match in re.finditer(r"(Lora(?: Hash| Weight)? \d+):\s*([^,]+)(?:,\s*|$)", other):
                key = match.group(1).strip()
                val = match.group(2).strip()
                num_match = re.search(r'\d+', key)
                if num_match:
                    idx = int(num_match.group())
                    if idx not in lora_dict: lora_dict[idx] = {}
                    if "Weight" in key: lora_dict[idx]['weight'] = val
                    elif "Hash" in key: lora_dict[idx]['hash'] = val
                    else: lora_dict[idx]['name'] = val
            for idx in sorted(lora_dict.keys()):
                name = lora_dict[idx].get('name', 'Unknown')
                weight = lora_dict[idx].get('weight', '1.0')
                lora_list.append(f"{name} (权重: {weight})")
        return pos, neg, lora_list

    def update_diff_panel(self):
        if not hasattr(self, 'diff_text_edit'): return
        
        if not getattr(self, 'is_compare_mode', False) or not self.compare_file1 or not self.compare_file2:
            self.diff_text_edit.clear()
            return
            
        path1 = os.path.join(self.current_folder, self.compare_file1)
        path2 = os.path.join(self.current_folder, self.compare_file2)
        
        pos1, neg1, loras1 = self._extract_image_params_for_diff(path1)
        pos2, neg2, loras2 = self._extract_image_params_for_diff(path2)
        
        def get_diff_html(list1, list2):
            diff = difflib.ndiff(list1, list2)
            res = ""
            has_diff = False
            for d in diff:
                code = d[:2]
                text = d[2:]
                if code == '- ':                         
                    res += f'<div style="color: #F44336; margin-bottom: 2px;">- {text}</div>'
                    has_diff = True
                elif code == '+ ':              
                    res += f'<div style="color: #4CAF50; margin-bottom: 2px;">+ {text}</div>'
                    has_diff = True
            return res if has_diff else ""

        p1_list = [x.strip() for x in pos1.split(',') if x.strip()]
        p2_list = [x.strip() for x in pos2.split(',') if x.strip()]
        n1_list = [x.strip() for x in neg1.split(',') if x.strip()]
        n2_list = [x.strip() for x in neg2.split(',') if x.strip()]
        
        diff_pos = get_diff_html(p1_list, p2_list)
        diff_neg = get_diff_html(n1_list, n2_list)
        diff_lora = get_diff_html(loras1, loras2)
        
        html = ""
        if not diff_pos and not diff_neg and not diff_lora:
            html = "<div style='color: #888; margin-top: 10px;'>✔️ 两张图片的提示词与 LoRA 配方完全相同。</div>"
        else:
            html += "<div style='margin-bottom: 10px;'><span style='color: #4CAF50;'><b>+ 右图(图2)新增</b></span> | <span style='color: #F44336;'><b>- 右图(图2)删减</b></span></div>"
            if diff_pos: html += "<b>🟢 正向提示词差异:</b><br>" + diff_pos + "<br>"
            if diff_neg: html += "<b>🔴 反向提示词差异:</b><br>" + diff_neg + "<br>"
            if diff_lora: html += "<b>🟣 LORA 差异:</b><br>" + diff_lora + "<br>"
                
        self.diff_text_edit.setHtml(html)

    def update_recipe_panel(self, file_path):
        lora_dict = {}          # <--- 新增：给 Lora 字典一个默认空字典兜底
        hashes_match = None     # <--- 新增：给哈希匹配一个默认空值兜底
        self.clear_recipe_panel()
        
        reader = QImageReader(file_path)
        keys = reader.textKeys()
        
        positive_prompt = ""
        negative_prompt = ""
        lora_text = ""
        other_text = ""

        if "parameters" in keys:
            raw_text = reader.text("parameters").strip()
            
            neg_marker = "Negative prompt:"
            
            steps_match = re.search(r'\bSteps:\s*\d+', raw_text)
            steps_idx = steps_match.start() if steps_match else -1
            
            neg_idx = raw_text.find(neg_marker)
            
            if steps_idx != -1 and neg_idx != -1 and steps_idx < neg_idx:
                steps_match = re.search(r'\bSteps:\s*\d+', raw_text[neg_idx:])
                steps_idx = neg_idx + steps_match.start() if steps_match else -1

            if neg_idx != -1 and steps_idx != -1:
                positive_prompt = raw_text[:neg_idx].strip()
                negative_prompt = raw_text[neg_idx + len(neg_marker):steps_idx].strip()
                other_text = raw_text[steps_idx:].strip()
            elif neg_idx != -1 and steps_idx == -1:
                positive_prompt = raw_text[:neg_idx].strip()
                negative_prompt = raw_text[neg_idx + len(neg_marker):].strip()
            elif neg_idx == -1 and steps_idx != -1:
                positive_prompt = raw_text[:steps_idx].strip()
                other_text = raw_text[steps_idx:].strip()
            else:
                positive_prompt = raw_text
                
            if positive_prompt.endswith(','): positive_prompt = positive_prompt[:-1].strip()
            if negative_prompt.endswith(','): negative_prompt = negative_prompt[:-1].strip()
            
            clean_other = other_text
            lora_dict = {}
            lora_pure_names = {}                                      
            
            for match in re.finditer(r"(Lora(?: Hash| Weight)? \d+):\s*([^,]+)(?:,\s*|$)", other_text):
                full_match = match.group(0)
                key = match.group(1).strip()
                val = match.group(2).strip()
                
                num_match = re.search(r'\d+', key)
                if num_match:
                    idx = int(num_match.group())
                    if idx not in lora_dict:
                        lora_dict[idx] = []
                    
                    if "Weight" in key:
                        val_colored = f'<span style="background-color: #F57C00; color: white;">&nbsp;{val}&nbsp;</span>'
                        lora_dict[idx].append(f"{key}: {val_colored}")
                    elif "Hash" in key:
                        lora_dict[idx].append(f"{key}: {val}")
                    else:
                        val_colored = f'<span style="background-color: #1976D2; color: white;">&nbsp;{val}&nbsp;</span>'
                        lora_dict[idx].append(f"{key}: {val_colored}")
                        lora_pure_names[idx] = val                   
                    
                clean_other = clean_other.replace(full_match, "")
            
            hashes_match = re.search(r'Lora hashes:\s*"([^"]+)"(?:,\s*|$)', clean_other)
            if hashes_match:
                clean_other = clean_other.replace(hashes_match.group(0), "")
                    
            clean_other = re.sub(r',\s*,', ',', clean_other)
            clean_other = clean_other.strip().strip(',')
            other_text = clean_other.strip()
        else:
            for key in keys:
                other_text += f"[{key}]\n{reader.text(key)}\n\n"

        def add_section(title, text, min_h=60, is_html=False):
            if not text or not text.strip(): return
            group = QGroupBox(title)
            group.setStyleSheet("""
                QGroupBox { 
                    font-weight: bold; 
                    color: #4CAF50; 
                    border: 1px solid #757575; 
                    border-radius: 6px; 
                    margin-top: 15px; 
                    padding-top: 10px;
                } 
                QGroupBox::title { 
                    subcontrol-origin: margin; 
                    left: 10px; 
                    padding: 0 5px; 
                }
            """)
            vbox = QVBoxLayout()
            te = QTextEdit()
            
            if is_html:
                te.setHtml(f"<div style='font-family: Consolas, \"Microsoft YaHei\"; font-size: 13px; line-height: 1.5;'>{text.strip()}</div>")
            else:
                te.setPlainText(text.strip())
                
            te.setReadOnly(True)
            te.setMinimumHeight(min_h)
            te.setStyleSheet("font-family: Consolas, 'Microsoft YaHei'; font-size: 13px; line-height: 1.5; border: none; background-color: transparent;")
            vbox.addWidget(te)
            group.setLayout(vbox)
            self.recipe_layout.addWidget(group)

        is_lora_only = self.show_only_lora_checkbox.isChecked()

        if not positive_prompt and not negative_prompt and not other_text:
            add_section("提示", "未检测到该图片的生成配方。\n可能原因：这不是一张由 SD 生成的原始图片，或者其元数据已被擦除。")
        else:
            if not is_lora_only:
                add_section("🟢 正向提示词 (Positive Prompt)", positive_prompt, 100)
                add_section("🔴 反向提示词 (Negative Prompt)", negative_prompt, 80)
            
            if lora_dict or hashes_match:
                group = QGroupBox("🟣 LORA 炼丹炉 (LoRAs)")
                group.setStyleSheet("""
                    QGroupBox { 
                        font-weight: bold; 
                        color: #4CAF50; 
                        border: 1px solid #757575; 
                        border-radius: 6px; 
                        margin-top: 15px; 
                        padding-top: 10px;
                    } 
                    QGroupBox::title { 
                        subcontrol-origin: margin; 
                        left: 10px; 
                        padding: 0 5px; 
                    }
                """)
                vbox = QVBoxLayout()
                
                if hashes_match:
                    hash_lbl = QLabel("Lora Hashes: " + hashes_match.group(1))
                    hash_lbl.setWordWrap(True)
                    hash_lbl.setStyleSheet("font-family: Consolas, 'Microsoft YaHei'; font-size: 13px;")
                    vbox.addWidget(hash_lbl)
                    
                for idx in sorted(lora_dict.keys()):
                    lora_html = ", ".join(lora_dict[idx])
                    lora_name = lora_pure_names.get(idx, "")
                    
                    row_widget = QWidget()
                    row_layout = QHBoxLayout(row_widget)
                    row_layout.setContentsMargins(0, 5, 0, 5)
                    
                    if is_lora_only and lora_name:
                        thumb_path = self.get_lora_thumb_from_db(lora_name)
                        if thumb_path and os.path.exists(thumb_path):
                            pixmap = QPixmap(thumb_path)
                            if not pixmap.isNull():
                                scaled_pixmap = pixmap.scaled(
                                    152,
                                    152,
                                    Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation
                                )
                                img_lbl = QLabel()
                                img_lbl.setPixmap(scaled_pixmap)
                                img_lbl.setAlignment(Qt.AlignmentFlag.AlignTop)
                                row_layout.addWidget(img_lbl)
                                
                    lbl = ClickableLoraLabel(lora_name, lora_html)
                    lbl.doubleClicked.connect(self.on_lora_double_clicked)
                    row_layout.addWidget(lbl)
                    
                    row_layout.addStretch() 
                    
                    if is_lora_only and lora_name:
                        is_active = lora_name in getattr(self, 'active_var_loras', set())
                        
                        if hasattr(self, 'var_search_btn') and self.var_search_btn.isChecked():
                            current_filename = os.path.basename(file_path)
                            if current_filename not in getattr(self, 'matched_lora_files', set()):
                                is_active = False
                                
                        var_box = VarCheckBoxLabel(lora_name, is_active)
                        var_box.toggled.connect(self.on_var_toggled)
                        row_layout.addWidget(var_box)
                    
                    vbox.addWidget(row_widget)
                    
                group.setLayout(vbox)
                self.recipe_layout.addWidget(group)

            if not is_lora_only:
                add_section("⚙️ 其他参数设定 (Settings)", other_text, 100)

        self.recipe_layout.addStretch()                 

    def set_compare_image(self, item, img_num):
        file_name = item.toolTip()
        file_path = item.data(Qt.ItemDataRole.UserRole)
        
        if img_num == 1:
            self.compare_pixmap1 = QPixmap(file_path)
            self.compare_file1 = file_name             
        else:
            self.compare_pixmap2 = QPixmap(file_path)
            self.compare_file2 = file_name             

        self.update_compare_slots_pixmaps()
            
        self.load_images(self.current_folder)
        
        self.update_diff_panel()

        if self.compare_pixmap1 and self.compare_pixmap2:
            self.scale_slider.setEnabled(True)
            self.fit_button.setEnabled(True)
            if hasattr(self, 'lr_switch_button'):
                self.lr_switch_button.setEnabled(True)            
            if hasattr(self, 'split_compare_button'):
                self.split_compare_button.setEnabled(True)
            if hasattr(self, 'onion_button'):
                self.onion_button.setEnabled(True)
            
            self.image_display_widget.show()
            self.image_display_widget.raise_()
            
            if self.fit_button.isChecked():
                self.fit_to_window_action()
            else:
                self.scale_slider.setValue(100)
                self.scale_image(100)

    def toggle_dual_preview_mode(self):
        self.is_dual_preview_mode = self.dual_preview_btn.isChecked()
        if self.is_dual_preview_mode:
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                self.onion_button.setChecked(False)
                if hasattr(self, 'opacity_slider'): self.opacity_slider.setEnabled(False)
                
            self.large_image_label.hide()
            self.dual_label_1.show()
            self.dual_label_2.show()
            
            if getattr(self, 'current_original_pixmap', None) and not self.current_original_pixmap.isNull():
                if self.dual_active_part == 1:
                    self.dual_pixmap_1 = self.current_original_pixmap
                else:
                    self.dual_pixmap_2 = self.current_original_pixmap
        else:
            self.large_image_label.show()
            self.dual_label_1.hide()
            self.dual_label_2.hide()
            
        self.scale_image(self.scale_slider.value())

    def toggle_lr_switch_mode(self):
        if self.lr_switch_button.isChecked():
            self.current_lr_image = 1 
            if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                self.onion_button.setChecked(False)
                if hasattr(self, 'opacity_slider'):
                    self.opacity_slider.setEnabled(False)
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'dual_preview_btn') and self.dual_preview_btn.isChecked():
                self.dual_preview_btn.setChecked(False)
                self.is_dual_preview_mode = False
                self.large_image_label.show()
                self.dual_label_1.hide()
                self.dual_label_2.hide()
        self.scale_image(self.scale_slider.value())

    def toggle_onion_mode(self):
        if self.onion_button.isChecked():
            self.onion_base_image = 1 
            self.onion_overlay_visible = True 
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(True)
            if hasattr(self, 'dual_preview_btn') and self.dual_preview_btn.isChecked():
                self.dual_preview_btn.setChecked(False)
                self.is_dual_preview_mode = False
                self.large_image_label.show()
                self.dual_label_1.hide()
                self.dual_label_2.hide()
        else:
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(False)
        self.scale_image(self.scale_slider.value())

    def toggle_split_compare_mode(self):
        if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                self.onion_button.setChecked(False)
                if hasattr(self, 'opacity_slider'):
                    self.opacity_slider.setEnabled(False)
            if hasattr(self, 'dual_preview_btn') and self.dual_preview_btn.isChecked():
                self.dual_preview_btn.setChecked(False)
                self.is_dual_preview_mode = False
                self.large_image_label.show()
                self.dual_label_1.hide()
                self.dual_label_2.hide()
        self.scale_image(self.scale_slider.value())

    def toggle_lr_switch_mode(self):
        if self.lr_switch_button.isChecked():
            self.current_lr_image = 1 
            if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                self.onion_button.setChecked(False)
                if hasattr(self, 'opacity_slider'):
                    self.opacity_slider.setEnabled(False)
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                self.split_compare_button.setChecked(False)
        self.scale_image(self.scale_slider.value())

    def toggle_onion_mode(self):
        if self.onion_button.isChecked():
            self.onion_base_image = 1 
            self.onion_overlay_visible = True 
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                self.split_compare_button.setChecked(False)
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(True)
        else:
            if hasattr(self, 'opacity_slider'):
                self.opacity_slider.setEnabled(False)
        self.scale_image(self.scale_slider.value())

    def toggle_split_compare_mode(self):
        if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
            if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                self.lr_switch_button.setChecked(False)
            if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                self.onion_button.setChecked(False)
                if hasattr(self, 'opacity_slider'):
                    self.opacity_slider.setEnabled(False)
        self.scale_image(self.scale_slider.value())

    def update_opacity_label_and_display(self, value):
        if hasattr(self, 'opacity_label'):
            self.opacity_label.setText(f"{value}%")
        if getattr(self, 'is_compare_mode', False) and hasattr(self, 'onion_button') and self.onion_button.isChecked():
            self.update_compare_display()

    def update_compare_display(self):
        if getattr(self, 'scaled_compare_pixmap1', None) is None or getattr(self, 'scaled_compare_pixmap2', None) is None:
            return
            
        if hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
            if getattr(self, 'current_lr_image', 1) == 1:
                self.large_image_label.setPixmap(self.scaled_compare_pixmap1)
            else:
                self.large_image_label.setPixmap(self.scaled_compare_pixmap2)
            return
            
        if hasattr(self, 'onion_button') and self.onion_button.isChecked():
            w = max(self.scaled_compare_pixmap1.width(), self.scaled_compare_pixmap2.width())
            h = max(self.scaled_compare_pixmap1.height(), self.scaled_compare_pixmap2.height())
            
            merged = QPixmap(w, h)
            merged.fill(Qt.GlobalColor.transparent)
            painter = QPainter(merged)
            
            base_pixmap = self.scaled_compare_pixmap1 if self.onion_base_image == 1 else self.scaled_compare_pixmap2
            overlay_pixmap = self.scaled_compare_pixmap2 if self.onion_base_image == 1 else self.scaled_compare_pixmap1
            
            painter.drawPixmap(0, 0, base_pixmap)
            
            if getattr(self, 'onion_overlay_visible', True):
                opacity = self.opacity_slider.value() / 100.0 if hasattr(self, 'opacity_slider') else 0.5
                painter.setOpacity(opacity)
                
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Darken)
                
                painter.drawPixmap(0, 0, overlay_pixmap)
                
            painter.setOpacity(1.0)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)                     
            font = QFont("Arial", 16, QFont.Weight.Bold)
            painter.setFont(font)
            text = "图 1 为底" if self.onion_base_image == 1 else "图 2 为底"
            
            fm = painter.fontMetrics()
            t_rect = fm.boundingRect(text)
            t_rect.adjust(-10, -5, 10, 5)           
            t_rect.moveTo(20, 20)        
            
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 150)))
            painter.drawRoundedRect(t_rect, 6, 6)
            
            painter.setPen(QColor("white"))
            painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, text)
            
            painter.end()
            self.large_image_label.setPixmap(merged)
            return
            
        if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
            w = max(self.scaled_compare_pixmap1.width(), self.scaled_compare_pixmap2.width())
            h = max(self.scaled_compare_pixmap1.height(), self.scaled_compare_pixmap2.height())
            
            merged = QPixmap(w, h)
            merged.fill(Qt.GlobalColor.transparent)
            painter = QPainter(merged)
            
            split = self.current_split_x
            if split < 0:
                split = w // 2                
                
            painter.setClipRect(0, 0, split, h)
            painter.drawPixmap(0, 0, self.scaled_compare_pixmap1)
            
            painter.setClipRect(split, 0, w - split, h)
            painter.drawPixmap(0, 0, self.scaled_compare_pixmap2)
            
            painter.setClipping(False)
            pen = QPen(Qt.GlobalColor.white, 2, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(split, 0, split, h)
            painter.end()
            
            self.large_image_label.setPixmap(merged)
            return

        if getattr(self, 'current_original_pixmap', None) and not self.current_original_pixmap.isNull():
            percent = self.scale_slider.value()
            new_width = max(1, int(self.current_original_pixmap.width() * (percent / 100.0)))
            new_height = max(1, int(self.current_original_pixmap.height() * (percent / 100.0)))
            scaled_pixmap = self.current_original_pixmap.scaled(
                new_width, new_height, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.large_image_label.setPixmap(scaled_pixmap)
        else:
            self.large_image_label.clear()
            self.large_image_label.setText("请在左侧点击缩略图进行单图预览，或在右侧开启具体对比功能")

    def update_compare_slots_pixmaps(self):
        if not getattr(self, 'is_compare_mode', False):
            return

        is_maximized = getattr(self, 'is_compare_maximized', False)

        if is_maximized:
            container_w = self.compare_slots_container.width()
            container_h = self.compare_slots_container.height()
            max_w = max(1, (container_w - 100) // 2)
            max_h = max(1, container_h - 20)
        
        if getattr(self, 'compare_pixmap1', None) and not self.compare_pixmap1.isNull():
            if is_maximized:
                tw, th = max_w, max_h
            else:
                tw = max(1, int(self.compare_pixmap1.width() * (self.thumb_percent / 100.0)))
                th = max(1, int(self.compare_pixmap1.height() * (self.thumb_percent / 100.0)))
            
            slot_pixmap1 = self.compare_pixmap1.scaled(
                tw, th, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.slot1_label.setPixmap(slot_pixmap1)

        if getattr(self, 'compare_pixmap2', None) and not self.compare_pixmap2.isNull():
            if is_maximized:
                tw, th = max_w, max_h
            else:
                tw = max(1, int(self.compare_pixmap2.width() * (self.thumb_percent / 100.0)))
                th = max(1, int(self.compare_pixmap2.height() * (self.thumb_percent / 100.0)))
            
            slot_pixmap2 = self.compare_pixmap2.scaled(
                tw, th, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.slot2_label.setPixmap(slot_pixmap2)

    def eventFilter(self, source, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if hasattr(self, 'dual_label_1') and source is self.dual_label_1:
                self.dual_active_part = 1
                self.dual_label_1.setStyleSheet("border: 3px solid #2196F3; background-color: #2e2e2e;")
                self.dual_label_2.setStyleSheet("border: 3px solid transparent; background-color: #2e2e2e;")
                return True
            if hasattr(self, 'dual_label_2') and source is self.dual_label_2:
                self.dual_active_part = 2
                self.dual_label_1.setStyleSheet("border: 3px solid transparent; background-color: #2e2e2e;")
                self.dual_label_2.setStyleSheet("border: 3px solid #2196F3; background-color: #2e2e2e;")
                return True

        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_S:
            self.is_s_key_pressed = True
        elif event.type() == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_S:
            self.is_s_key_pressed = False

        if getattr(self, 'is_dual_preview_mode', False) and hasattr(event, 'key') and event.key() == Qt.Key.Key_Space:
            focus_w = QApplication.focusWidget()
            if not isinstance(focus_w, (QLineEdit, QTextEdit, QComboBox)):
                if not event.isAutoRepeat():                  
                    if event.type() == QEvent.Type.KeyPress:
                        self.is_space_pressed = True
                        
                        if self.dual_label_1.underMouse():
                            self.space_zoom_part = 1
                        elif self.dual_label_2.underMouse():
                            self.space_zoom_part = 2
                        else:
                            self.space_zoom_part = getattr(self, 'dual_active_part', 1)
                            
                        if self.space_zoom_part == 1:
                            self.dual_label_2.hide()
                        else:
                            self.dual_label_1.hide()
                            
                        if self.fit_button.isChecked():
                            self.fit_to_window_action()
                        else:
                            self.scale_image(self.scale_slider.value())
                        return True
                        
                    elif event.type() == QEvent.Type.KeyRelease:
                        self.is_space_pressed = False
                        self.dual_label_1.show()
                        self.dual_label_2.show()
                        
                        if self.fit_button.isChecked():
                            self.fit_to_window_action()
                        else:
                            self.scale_image(self.scale_slider.value())
                        return True

        if event.type() == QEvent.Type.KeyPress:
            
            if getattr(self, 'is_dual_preview_mode', False) and getattr(self, 'is_space_pressed', False):
                if event.key() == Qt.Key.Key_Left:
                    self.space_zoom_part = 1
                    self.dual_label_2.hide()
                    self.dual_label_1.show()
                    if self.fit_button.isChecked():
                        self.fit_to_window_action()
                    else:
                        self.scale_image(self.scale_slider.value())
                    return True
                    
                elif event.key() == Qt.Key.Key_Right:
                    self.space_zoom_part = 2
                    self.dual_label_1.hide()
                    self.dual_label_2.show()
                    if self.fit_button.isChecked():
                        self.fit_to_window_action()
                    else:
                        self.scale_image(self.scale_slider.value())
                    return True
            
            if getattr(self, 'is_compare_mode', False) and hasattr(self, 'lr_switch_button') and self.lr_switch_button.isChecked():
                if event.key() == Qt.Key.Key_Left:
                    self.current_lr_image = 1
                    self.update_compare_display()
                    return True 
                elif event.key() == Qt.Key.Key_Right:
                    self.current_lr_image = 2
                    self.update_compare_display()
                    return True 
                    
            if getattr(self, 'is_compare_mode', False) and hasattr(self, 'onion_button') and self.onion_button.isChecked():
                if event.key() == Qt.Key.Key_Down:
                    self.onion_base_image = 2 if getattr(self, 'onion_base_image', 1) == 1 else 1
                    self.update_compare_display()
                    return True

        if hasattr(self, 'image_display_widget') and source is self.image_display_widget:
            if event.type() == QEvent.Type.Resize:
                if hasattr(self, 'fit_button') and self.fit_button.isChecked():
                    self.fit_to_window_action()
                
        if hasattr(self, 'compare_slots_container') and source is self.compare_slots_container:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                if getattr(self, 'is_compare_mode', False):
                    self.is_compare_maximized = not getattr(self, 'is_compare_maximized', False)
                    if self.is_compare_maximized:
                        self.list_widget.hide()
                        if hasattr(self, 'diff_text_edit'): self.diff_text_edit.hide()              
                    else:
                        self.list_widget.show()
                        if hasattr(self, 'diff_text_edit'): self.diff_text_edit.show()              
                return True
            elif event.type() == QEvent.Type.Resize:
                if getattr(self, 'is_compare_mode', False):
                    self.update_compare_slots_pixmaps()

        if getattr(self, 'is_compare_mode', False) and hasattr(self, 'large_image_label') and source is self.large_image_label:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                if hasattr(self, 'onion_button') and self.onion_button.isChecked():
                    self.onion_overlay_visible = not getattr(self, 'onion_overlay_visible', True)
                    self.update_compare_display()
                    return True
            elif event.type() == QEvent.Type.MouseMove:
                if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                    if getattr(self, 'scaled_compare_pixmap1', None) and getattr(self, 'scaled_compare_pixmap2', None):
                        label_w = self.large_image_label.width()
                        pix_w = max(self.scaled_compare_pixmap1.width(), self.scaled_compare_pixmap2.width())
                        offset_x = max(0, (label_w - pix_w) // 2)
                        
                        real_x = event.pos().x() - offset_x
                        self.current_split_x = max(0, min(pix_w, real_x))
                        self.update_compare_display()
                        
            elif event.type() == QEvent.Type.Leave:
                if hasattr(self, 'split_compare_button') and self.split_compare_button.isChecked():
                    if getattr(self, 'scaled_compare_pixmap1', None):
                        self.current_split_x = -1
                        self.update_compare_display()
        
        return super().eventFilter(source, event)

    def toggle_scoring_mode(self):
        self.is_scoring_mode = self.score_btn.isChecked()
        if self.current_folder and os.path.exists(self.current_folder):
            self.load_images(self.current_folder)

    def on_item_double_clicked(self, item):
        if not getattr(self, 'is_scoring_mode', False):
            return
            
        file_name = item.toolTip()
        if not self.current_folder or not file_name:
            return
            
        states = self.folder_states.setdefault(self.current_folder, {})
        
        backup = getattr(self, 'backup_folder_states', None)
        
        old_states = states.copy()
        
        current_state = states.get(file_name, 0)
        backup_state = backup.get(file_name, 0) if backup is not None else 0
        
        modifiers = QApplication.keyboardModifiers()
        is_alt_pressed = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        is_s_pressed = getattr(self, 'is_s_key_pressed', False)
        
        if is_s_pressed:
            if current_state == -2:
                del states[file_name]
                if backup is not None and file_name in backup: del backup[file_name]
            else:
                self._remove_sequence_number(states, current_state)
                states[file_name] = -2
                if backup is not None:
                    self._remove_sequence_number(backup, backup_state)
                    backup[file_name] = -2
                    
        elif is_alt_pressed:
            if current_state == -1:
                del states[file_name]
                if backup is not None and file_name in backup: del backup[file_name]
            else:
                self._remove_sequence_number(states, current_state)
                states[file_name] = -1
                if backup is not None:
                    self._remove_sequence_number(backup, backup_state)
                    backup[file_name] = -1
                    
        else:
            if current_state > 0:
                self._remove_sequence_number(states, current_state)
                del states[file_name]
                if backup is not None:
                    self._remove_sequence_number(backup, backup_state)
                    if file_name in backup: del backup[file_name]
            else:
                self._remove_sequence_number(states, current_state)
                max_seq = 0
                for val in states.values():
                    if val > 0 and val > max_seq: max_seq = val
                states[file_name] = max_seq + 1
                
                if backup is not None:
                    self._remove_sequence_number(backup, backup_state)
                    max_seq_b = 0
                    for val in backup.values():
                        if val > 0 and val > max_seq_b: max_seq_b = val
                    backup[file_name] = max_seq_b + 1
                
        self.save_folder_scores_to_db(self.current_folder)
        
        if is_alt_pressed or is_s_pressed:
            affected_files = set()
            for k in set(old_states.keys()).union(states.keys()):
                if old_states.get(k, 0) != states.get(k, 0):
                    affected_files.add(k)
                    
            for i in range(self.list_widget.count()):
                list_item = self.list_widget.item(i)
                if list_item.toolTip() in affected_files:
                    self._update_single_item_icon(list_item, list_item.toolTip())
        else:
            self.load_images(self.current_folder)
        
        if is_alt_pressed or is_s_pressed:
            affected_files = set()
            for k in set(old_states.keys()).union(states.keys()):
                if old_states.get(k, 0) != states.get(k, 0):
                    affected_files.add(k)
                    
            for i in range(self.list_widget.count()):
                list_item = self.list_widget.item(i)
                if list_item.toolTip() in affected_files:
                    self._update_single_item_icon(list_item, list_item.toolTip())
        else:
            self.load_images(self.current_folder)
    def _update_single_item_icon(self, item, file):
        file_path = os.path.join(self.current_folder, file)
        pixmap = QPixmap(file_path)
        if pixmap.isNull():
            return
            
        target_width = int(pixmap.width() * (self.thumb_percent / 100.0))
        target_height = int(pixmap.height() * (self.thumb_percent / 100.0))
        scaled_pixmap = pixmap.scaled(
            target_width, 
            target_height, 
            Qt.AspectRatioMode.KeepAspectRatio, 
            Qt.TransformationMode.SmoothTransformation
        )

        states = getattr(self, 'folder_states', {}).get(self.current_folder, {})
        state = states.get(file, 0)
        
        is_comp1 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file1', None))
        is_comp2 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file2', None))
        is_matched = file in getattr(self, 'matched_lora_files', set())
        
        is_comp2 = getattr(self, 'is_compare_mode', False) and (file == getattr(self, 'compare_file2', None))
        is_matched = file in getattr(self, 'matched_lora_files', set())
        
        is_locked = False
        if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None):
            is_locked = self.contrast_groups.get(self.current_folder, {}).get(self.current_contrast_group, {}).get(file, 0) == 1
        
        if state != 0 or is_comp1 or is_comp2 or is_matched or is_locked:
            draw_pixmap = scaled_pixmap.copy()
            painter = QPainter(draw_pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            if is_locked:
                font = QFont("Segoe UI Emoji", 14)
                painter.setFont(font)
                fm = painter.fontMetrics()
                t_rect = fm.boundingRect("🔒")
                t_rect.moveTo(10, 10)
                
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                bg_rect = t_rect.adjusted(-4, -4, 4, 4)
                painter.drawRoundedRect(bg_rect, 4, 4)
                
                painter.setPen(QColor("#FFD700"))
                painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, "🔒")
            
            if is_matched:
                pen = QPen(QColor("#9C27B0"), 6)
                pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(3, 3, draw_pixmap.width() - 6, draw_pixmap.height() - 6)
            
            if state != 0:
                font = QFont("Arial", 10, QFont.Weight.Bold)
                painter.setFont(font)
                radius = 12
                margin = 5
                cx = draw_pixmap.width() - radius - margin
                cy = radius + margin
                
                if state > 0:
                    painter.setBrush(QBrush(QColor("#4CAF50")))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                    
                    painter.setPen(QColor("white"))
                    text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, str(state))
                    
                elif state == -1:
                    painter.setBrush(QBrush(QColor("#F44336")))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                    
                    painter.setPen(QPen(QColor("white"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawLine(cx - radius + 6, cy, cx + radius - 6, cy)
                    
                elif state == -2:
                    painter.setBrush(QBrush(QColor("#FFC107")))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                    
                    painter.setPen(QColor("white"))
                    star_font = QFont("Arial", 14)
                    painter.setFont(star_font)
                    text_rect = QRect(cx - radius, cy - radius, radius * 2, radius * 2)
                    text_rect.adjust(0, -1, 0, -1)
                    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "★")
                elif state == -3:
                    painter.setBrush(QBrush(QColor("#607D8B")))
                    painter.setPen(Qt.PenStyle.NoPen)
                    bottom_cx = draw_pixmap.width() - radius - margin
                    bottom_cy = draw_pixmap.height() - radius - margin
                    painter.drawEllipse(bottom_cx - radius, bottom_cy - radius, radius * 2, radius * 2)
                    
                    painter.setPen(QColor("white"))
                    bottom_font = QFont("Microsoft YaHei", 10, QFont.Weight.Bold)
                    painter.setFont(bottom_font)
                    text_rect = QRect(bottom_cx - radius, bottom_cy - radius, radius * 2, radius * 2)
                    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "底")
            
            if is_comp1 or is_comp2:
                font = QFont("Arial", 11, QFont.Weight.Bold)
                painter.setFont(font)
                text = "图 1" if is_comp1 else "图 2"
                if is_comp1 and is_comp2:
                    text = "图1/2"
                
                fm = painter.fontMetrics()
                t_rect = fm.boundingRect(text)
                t_rect.adjust(-6, -3, 6, 3)
                t_rect.moveTo(5, draw_pixmap.height() - t_rect.height() - 5)
                
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor("#FF9800")))
                painter.drawRoundedRect(t_rect, 4, 4)
                
                painter.setPen(QColor("white"))
                painter.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, text)

            painter.end()
            item.setIcon(QIcon(draw_pixmap))
        else:
            item.setIcon(QIcon(scaled_pixmap))
    
    def on_items_reordered(self, dragged_filenames, drop_index):
        if not self.current_folder: return

        if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked():
            if not hasattr(self, 'freq_search_custom_order') or not self.freq_search_custom_order:
                self.freq_search_custom_order = []
                for i in range(self.list_widget.count()):
                    it = self.list_widget.item(i)
                    f = it.toolTip()
                    if f and not it.data(Qt.ItemDataRole.UserRole + 6) and not it.data(Qt.ItemDataRole.UserRole + 7):
                        self.freq_search_custom_order.append(f)
            
            ordered_keys = self.freq_search_custom_order
            for f in dragged_filenames:
                if f in ordered_keys:
                    ordered_keys.remove(f)
                    
            insert_idx = 0
            for i in range(drop_index):
                it = self.list_widget.item(i)
                if it and it.toolTip() and not it.data(Qt.ItemDataRole.UserRole + 6) and not it.data(Qt.ItemDataRole.UserRole + 7):
                    if it.toolTip() not in dragged_filenames:
                        insert_idx += 1
                        
            insert_idx = min(insert_idx, len(ordered_keys))
            for i, f in enumerate(dragged_filenames):
                ordered_keys.insert(insert_idx + i, f)
                
            QTimer.singleShot(0, lambda: self.toggle_freq_search(force_refresh=True))
            return

        if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None):
            group_files = self.contrast_groups.get(self.current_folder, {}).get(self.current_contrast_group, {})
            ordered_keys = list(group_files.keys())           
            
            for f in dragged_filenames:
                if f in ordered_keys: ordered_keys.remove(f)
                    
            max_insert_idx = len(ordered_keys)
            insert_idx = min(drop_index, max_insert_idx)
            for i, f in enumerate(dragged_filenames):
                ordered_keys.insert(insert_idx + i, f)
                
            new_group_files = {}
            for k in ordered_keys:
                new_group_files[k] = group_files.get(k, 0) 
                
            self.contrast_groups[self.current_folder][self.current_contrast_group] = new_group_files
            self.save_contrast_group_to_db(self.current_folder, self.current_contrast_group)
            QTimer.singleShot(0, lambda: self.load_images(self.current_folder))
            return
        
        states = self.folder_states.setdefault(self.current_folder, {})
        green_items = [(f, s) for f, s in states.items() if s > 0]
        green_items.sort(key=lambda x: x[1])
        green_filenames = [x[0] for x in green_items]
        
        for f in dragged_filenames:
            if f in green_filenames: green_filenames.remove(f)
                
        max_insert_idx = len(green_filenames)
        insert_idx = min(drop_index, max_insert_idx)
        for i, f in enumerate(dragged_filenames):
            green_filenames.insert(insert_idx + i, f)
            
        for i, f in enumerate(green_filenames):
            states[f] = i + 1
            
        self.save_folder_scores_to_db(self.current_folder)
        QTimer.singleShot(0, lambda: self.load_images(self.current_folder))

    def on_item_swapped(self, file1, file2):
        if not self.current_folder: return

        if hasattr(self, 'freq_search_btn') and self.freq_search_btn.isChecked():
            if not hasattr(self, 'freq_search_custom_order') or not self.freq_search_custom_order:
                self.freq_search_custom_order = []
                for i in range(self.list_widget.count()):
                    it = self.list_widget.item(i)
                    f = it.toolTip()
                    if f and not it.data(Qt.ItemDataRole.UserRole + 6) and not it.data(Qt.ItemDataRole.UserRole + 7):
                        self.freq_search_custom_order.append(f)
            
            ordered_keys = self.freq_search_custom_order
            if file1 in ordered_keys and file2 in ordered_keys:
                idx1, idx2 = ordered_keys.index(file1), ordered_keys.index(file2)
                ordered_keys[idx1], ordered_keys[idx2] = ordered_keys[idx2], ordered_keys[idx1]
            
            QTimer.singleShot(0, lambda: self.toggle_freq_search(force_refresh=True))
            return
        
        if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None):
            group_files = self.contrast_groups.get(self.current_folder, {}).get(self.current_contrast_group, {})
            ordered_keys = list(group_files.keys())
            if file1 in ordered_keys and file2 in ordered_keys:
                idx1, idx2 = ordered_keys.index(file1), ordered_keys.index(file2)
                ordered_keys[idx1], ordered_keys[idx2] = ordered_keys[idx2], ordered_keys[idx1]
                
                new_group_files = {}
                for k in ordered_keys:
                    new_group_files[k] = group_files.get(k, 0)
                    
                self.contrast_groups[self.current_folder][self.current_contrast_group] = new_group_files
                self.save_contrast_group_to_db(self.current_folder, self.current_contrast_group)
                QTimer.singleShot(0, lambda: self.load_images(self.current_folder))
            return
        
        states = self.folder_states.setdefault(self.current_folder, {})
        state1 = states.get(file1, 0)
        state2 = states.get(file2, 0)
        if state1 > 0 and state2 > 0:
            states[file1] = state2
            states[file2] = state1
            self.save_folder_scores_to_db(self.current_folder)
            QTimer.singleShot(0, lambda: self.load_images(self.current_folder))

    def on_items_cleared(self, filenames_to_clear):
        if not self.current_folder: return
        
        if getattr(self, 'is_contrast_group_mode', False) and getattr(self, 'current_contrast_group', None):
            for f in filenames_to_clear:
                self.remove_from_contrast_group(f)              
            return
        
        states = self.folder_states.setdefault(self.current_folder, {})
        backup = getattr(self, 'backup_folder_states', None)
        changed = False
        
        for f in filenames_to_clear:
            if states.get(f, 0) > 0:
                del states[f]
                changed = True
            if backup is not None and backup.get(f, 0) > 0:
                del backup[f]
                
        if changed:
            green_items = [(f, s) for f, s in states.items() if s > 0]
            green_items.sort(key=lambda x: x[1])
            for i, (f, _) in enumerate(green_items): states[f] = i + 1
                
            if backup is not None:
                green_backup = [(f, s) for f, s in backup.items() if s > 0]
                green_backup.sort(key=lambda x: x[1])
                for i, (f, _) in enumerate(green_backup): backup[f] = i + 1
                
            self.save_folder_scores_to_db(self.current_folder)
            QTimer.singleShot(0, lambda: self.load_images(self.current_folder))

    def _remove_sequence_number(self, states, state_to_remove):
        if state_to_remove > 0:
            for k, v in states.items():
                if v > state_to_remove:
                    states[k] = v - 1

    def _get_image_loras(self, file_path):
        reader = QImageReader(file_path)
        if "parameters" not in reader.textKeys():
            return []
            
        text = reader.text("parameters")
        steps_match = re.search(r'\bSteps:\s*\d+', text)
        if not steps_match: 
            return []
            
        other_text = text[steps_match.start():]
        lora_dict = {}
        for match in re.finditer(r"(Lora(?: Hash| Weight)? \d+):\s*([^,]+)(?:,\s*|$)", other_text):
            key = match.group(1).strip()
            val = match.group(2).strip()
            num_match = re.search(r'\d+', key)
            if num_match:
                idx = int(num_match.group())
                if idx not in lora_dict: lora_dict[idx] = {}
                if "Weight" in key: lora_dict[idx]['weight'] = val
                elif "Hash" in key: lora_dict[idx]['hash'] = val
                else: lora_dict[idx]['name'] = val
        
        res = []
        for idx in sorted(lora_dict.keys()):
            n = lora_dict[idx].get('name', '')
            w = lora_dict[idx].get('weight', '1.0')
            if n: res.append((n, w))
        return res

    def open_toolbox(self):
        if hasattr(self, 'toolbox_win') and self.toolbox_win.isVisible():
            self.toolbox_win.raise_()
            self.toolbox_win.activateWindow()
            return
            
        self.toolbox_win = ToolboxDialog(self, self)
        self.toolbox_win.setModal(False)
        self.toolbox_win.setWindowFlags(self.toolbox_win.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.toolbox_win.show()
    def open_pose_window(self):
        if hasattr(self, 'pose_win') and self.pose_win.isVisible():
            self.pose_win.raise_()
            self.pose_win.activateWindow()
            self.pose_win.load_poses()              
            return
            
        self.pose_win = PoseManagerDialog(self, None)
        self.pose_win.show()

    def open_search_dialog(self):
        if hasattr(self, 'lora_search_win') and self.lora_search_win.isVisible():
            self.lora_search_win.close()
            return

        if not self.current_folder or not os.path.exists(self.current_folder):
            QMessageBox.information(self, "提示", "请先在左侧选择一个有效的文件夹！")
            return
            
        all_loras = set()
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        for file in files:
            path = os.path.join(self.current_folder, file)
            loras = self._get_image_loras(path)
            for n, w in loras:
                all_loras.add(n)
                
        self.lora_search_win = LoraSearchDialog(all_loras, self, None)
        self.lora_search_win.show()

    def apply_lora_search(self, conditions, is_incremental=False):
        self.matched_lora_files.clear()
        
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        target_count = len(conditions)
        
        for file in files:
            path = os.path.join(self.current_folder, file)
            img_loras = self._get_image_loras(path)
            
            if is_incremental:
                if len(img_loras) < target_count:
                    continue                                     
            else:
                if len(img_loras) != target_count:
                    continue              
                
            if target_count == 0:
                self.matched_lora_files.add(file)
                continue
                
            matched = False
            for perm in itertools.permutations(img_loras, target_count):
                valid_perm = True
                for i, (c_name, c_weight) in enumerate(conditions):
                    img_n, img_w = perm[i]
                    
                    if c_name.upper() != "X" and c_name != img_n:
                        valid_perm = False
                        break
                        
                    if c_weight.upper() != "X":
                        try:
                            if float(c_weight) != float(img_w):
                                valid_perm = False
                                break
                        except ValueError:
                            if c_weight != img_w:
                                valid_perm = False
                                break
                                
                if valid_perm:
                    matched = True
                    break
                    
            if matched:
                self.matched_lora_files.add(file)
                
        self.load_images(self.current_folder)
        

    def group_by_lora(self):
        if not self.current_folder or not os.path.exists(self.current_folder):
            self.group_lora_btn.setChecked(False)
            QMessageBox.information(self, "提示", "请先在左侧选择一个有效的文件夹！")
            return

        if self.group_lora_btn.isChecked():
            valid_extensions = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
            files = [f for f in os.listdir(self.current_folder) if os.path.splitext(f)[1].lower() in valid_extensions]
            
            if not files: return

            states = self.folder_states.setdefault(self.current_folder, {})
            
            self.backup_folder_states = states.copy()
            
            green_files = [f for f in files if states.get(f, 0) > 0]
            green_files.sort(key=lambda f: states[f])               
            
            other_files = [f for f in files if states.get(f, 0) <= 0]
            other_files.sort(key=lambda f: os.path.getmtime(os.path.join(self.current_folder, f)))           
            
            def get_sig(filename):
                path = os.path.join(self.current_folder, filename)
                loras = self._get_image_loras(path)
                return tuple(sorted([n for n, w in loras]))
                
            new_green_order = []
            seen_green_sigs = set()
            green_groups = []
            
            for f in green_files:
                sig = get_sig(f)
                if sig in seen_green_sigs: continue
                seen_green_sigs.add(sig)
                
                group = [gf for gf in green_files if get_sig(gf) == sig]
                new_green_order.extend(group)
                if len(group) > 1: 
                    green_groups.append(group)
                    
            for i, f in enumerate(new_green_order):
                states[f] = i + 1
            self.save_folder_scores_to_db(self.current_folder)
            
            new_other_order = []
            seen_other_sigs = set()
            other_groups = []
            
            for f in other_files:
                sig = get_sig(f)
                if sig in seen_other_sigs: continue
                seen_other_sigs.add(sig)
                
                group = [of for of in other_files if get_sig(of) == sig]
                new_other_order.extend(group)
                if len(group) > 1:
                    other_groups.append(group)
                    
            self.lora_group_order_dict = {f: i for i, f in enumerate(new_other_order)}
            
            self.current_lora_groups = green_groups + other_groups
            
            self.load_images(self.current_folder)
            
        else:
            if getattr(self, 'backup_folder_states', None) is not None:
                self.folder_states[self.current_folder] = self.backup_folder_states.copy()
                self.save_folder_scores_to_db(self.current_folder)
                self.backup_folder_states = None
                
            self.current_lora_groups = []
            self.lora_group_order_dict = {}
            
            self.load_images(self.current_folder)

    def init_db(self):
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image_scores.db")
        self.db_conn = sqlite3.connect(db_path)
        cursor = self.db_conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS scores (
                folder_path TEXT,
                file_name TEXT,
                state INTEGER,
                PRIMARY KEY (folder_path, file_name)
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS lora_thumbs (
                lora_name TEXT PRIMARY KEY,
                thumb_path TEXT
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS folder_active_combos (
                folder_path TEXT PRIMARY KEY,
                active_combo_json TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS global_poses (
                file_path TEXT PRIMARY KEY,
                sort_order INTEGER DEFAULT 0
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS global_poses (
                file_path TEXT PRIMARY KEY,
                sort_order INTEGER DEFAULT 0
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS evolution_saves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                folder_path TEXT,
                save_time TEXT,
                lora_names TEXT,
                nodes_data TEXT
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS best_lora_images (
                folder_path TEXT,
                lora_name TEXT,
                file_name TEXT,
                PRIMARY KEY (folder_path, lora_name)
            )
        ''')
        self.db_conn.commit()

    def init_db(self):
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image_scores.db")
        self.db_conn = sqlite3.connect(db_path)
        cursor = self.db_conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS scores (
                folder_path TEXT,
                file_name TEXT,
                state INTEGER,
                PRIMARY KEY (folder_path, file_name)
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS lora_thumbs (
                lora_name TEXT PRIMARY KEY,
                thumb_path TEXT
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS contrast_groups (
                folder_path TEXT,
                group_name TEXT,
                file_name TEXT,
                is_locked INTEGER DEFAULT 0,
                sort_order INTEGER DEFAULT 0,
                PRIMARY KEY (folder_path, group_name, file_name)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS precise_images (
                folder_path TEXT,
                file_name TEXT,
                PRIMARY KEY (folder_path, file_name)
            )
        ''')

        try: cursor.execute('ALTER TABLE contrast_groups ADD COLUMN is_locked INTEGER DEFAULT 0')
        except sqlite3.OperationalError: pass
        try: cursor.execute('ALTER TABLE contrast_groups ADD COLUMN sort_order INTEGER DEFAULT 0')
        except sqlite3.OperationalError: pass
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS folder_lora_combo (
                folder_path TEXT PRIMARY KEY,
                slot1 TEXT, slot2 TEXT, slot3 TEXT, slot4 TEXT, slot5 TEXT, slot6 TEXT, slot7 TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS folder_lora_order (
                folder_path TEXT PRIMARY KEY,
                lora_order TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS folder_combo_list_history (
                folder_path TEXT PRIMARY KEY,
                combo_text TEXT,
                is_compat INTEGER,
                combos_json TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS folder_active_combos (
                folder_path TEXT PRIMARY KEY,
                active_combo_json TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS global_poses (
                file_path TEXT PRIMARY KEY,
                sort_order INTEGER DEFAULT 0
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS evolution_saves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                folder_path TEXT,
                save_time TEXT,
                lora_names TEXT,
                nodes_data TEXT
            )
        ''')
        self.db_conn.commit()

    def add_global_pose(self, file_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT MAX(sort_order) FROM global_poses')
        max_val = cursor.fetchone()[0]
        next_order = (max_val if max_val is not None else 0) + 1
        cursor.execute('INSERT OR IGNORE INTO global_poses (file_path, sort_order) VALUES (?, ?)', (file_path, next_order))
        self.db_conn.commit()

    def remove_global_pose(self, file_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('DELETE FROM global_poses WHERE file_path = ?', (file_path,))
        self.db_conn.commit()

    def get_global_poses(self):
        if not hasattr(self, 'db_conn'): return []
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT file_path FROM global_poses ORDER BY sort_order ASC')
        return [row[0] for row in cursor.fetchall()]

    def save_global_poses_order(self, paths_list):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        for idx, path in enumerate(paths_list):
            cursor.execute('UPDATE global_poses SET sort_order = ? WHERE file_path = ?', (idx, path))
        self.db_conn.commit()

    def get_folder_lora_order(self, folder_path):
        if not hasattr(self, 'db_conn'): return []
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT lora_order FROM folder_lora_order WHERE folder_path = ?', (folder_path,))
        row = cursor.fetchone()
        if row and row[0]:
            return row[0].split(',')
        return []

    def save_folder_lora_order(self, folder_path, lora_list):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        order_str = ",".join(lora_list)
        cursor.execute('REPLACE INTO folder_lora_order (folder_path, lora_order) VALUES (?, ?)', (folder_path, order_str))
        self.db_conn.commit()

    def load_combo_list_history_from_db(self):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT folder_path, combo_text, is_compat, combos_json FROM folder_combo_list_history')
        for row in cursor.fetchall():
            folder_path, combo_text, is_compat, combos_json = row
            try:
                raw_combos = json.loads(combos_json)
                combos = {int(k): [tuple(combo) for combo in v] for k, v in raw_combos.items()}
            except Exception:
                combos = {}
            self.folder_combo_list_history[folder_path] = {
                'combo_text': combo_text,
                'is_compat': bool(is_compat),
                'combos': combos
            }

    def save_combo_list_history_to_db(self, folder_path):
        if not hasattr(self, 'db_conn') or folder_path not in self.folder_combo_list_history: return
        history = self.folder_combo_list_history[folder_path]
        cursor = self.db_conn.cursor()
        combos_json = json.dumps(history.get('combos', {}), ensure_ascii=False)
        cursor.execute('''
            REPLACE INTO folder_combo_list_history (folder_path, combo_text, is_compat, combos_json)
            VALUES (?, ?, ?, ?)
        ''', (folder_path, history.get('combo_text', '4'), int(history.get('is_compat', True)), combos_json))
        self.db_conn.commit()

    def load_active_combos_from_db(self):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        try:
            cursor.execute('SELECT folder_path, active_combo_json FROM folder_active_combos')
            for row in cursor.fetchall():
                folder_path, active_combo_json = row
                try:
                    combo_tuple = tuple(json.loads(active_combo_json))
                    self.folder_active_combos[folder_path] = combo_tuple
                except Exception:
                    pass
        except sqlite3.OperationalError:
            pass            

    def save_active_combo_to_db(self, folder_path):
        if not hasattr(self, 'db_conn') or folder_path not in self.folder_active_combos: return
        active_combo = self.folder_active_combos[folder_path]
        cursor = self.db_conn.cursor()
        combo_json = json.dumps(active_combo, ensure_ascii=False)
        cursor.execute('''
            REPLACE INTO folder_active_combos (folder_path, active_combo_json)
            VALUES (?, ?)
        ''', (folder_path, combo_json))
        self.db_conn.commit()

    def load_scores_from_db(self):
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT folder_path, file_name, state FROM scores')
        for row in cursor.fetchall():
            folder, file, state = row
            if folder not in self.folder_states:
                self.folder_states[folder] = {}
            self.folder_states[folder][file] = state

        self.contrast_groups = {}
        try:
            cursor.execute('SELECT folder_path, group_name, file_name, is_locked FROM contrast_groups ORDER BY sort_order ASC')
            rows = cursor.fetchall()
        except sqlite3.OperationalError:
            cursor.execute('SELECT folder_path, group_name, file_name FROM contrast_groups')
            rows = [(r[0], r[1], r[2], 0) for r in cursor.fetchall()]

        for row in rows:
            folder, gname, fname, is_locked = row
            if folder not in self.contrast_groups:
                self.contrast_groups[folder] = {}
            if gname not in self.contrast_groups[folder]:
                self.contrast_groups[folder][gname] = {}
            self.contrast_groups[folder][gname][fname] = is_locked
        self.precise_images = {}
        try:
            cursor.execute('SELECT folder_path, file_name FROM precise_images')
            for row in cursor.fetchall():
                folder, file = row                           
                if folder not in self.precise_images:
                    self.precise_images[folder] = set()
                self.precise_images[folder].add(file)
        except sqlite3.OperationalError:
            pass
            
        self.best_lora_images = {}
        try:
            cursor.execute('SELECT folder_path, lora_name, file_name FROM best_lora_images')
            for row in cursor.fetchall():
                folder, lora, file = row
                if folder not in self.best_lora_images:
                    self.best_lora_images[folder] = {}
                self.best_lora_images[folder][lora] = file
        except sqlite3.OperationalError:
            pass
            

    def save_folder_scores_to_db(self, folder_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('DELETE FROM scores WHERE folder_path = ?', (folder_path,))
        if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked() and getattr(self, 'backup_folder_states', None) is not None:
            states_to_save = self.backup_folder_states
        else:
            states_to_save = self.folder_states.get(folder_path, {})
        for file_name, state in states_to_save.items():
            cursor.execute('INSERT INTO scores (folder_path, file_name, state) VALUES (?, ?, ?)',
                           (folder_path, file_name, state))
        self.db_conn.commit()

    def closeEvent(self, event):
        if hasattr(self, 'image_display_widget') and self.image_display_widget:
            self.image_display_widget.close()
            
        if hasattr(self, 'lora_search_win') and self.lora_search_win: self.lora_search_win.close()
        if hasattr(self, 'lora_combo_win') and self.lora_combo_win: self.lora_combo_win.close()
        if hasattr(self, 'combo_list_win') and self.combo_list_win: self.combo_list_win.close()
        if hasattr(self, 'toolbox_win') and self.toolbox_win: self.toolbox_win.close()
        if hasattr(self, 'pose_win') and self.pose_win: self.pose_win.close()                  
        if hasattr(self, 'lora_screenshot_win') and self.lora_screenshot_win: self.lora_screenshot_win.close()               
        
        if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked():
            if getattr(self, 'backup_folder_states', None) is not None:
                self.folder_states[self.current_folder] = self.backup_folder_states.copy()
                if hasattr(self, 'db_conn'):
                    self.save_folder_scores_to_db(self.current_folder)
        if hasattr(self, 'db_conn'):
            self.db_conn.close()
            
        if hasattr(self, 'current_folder') and self.current_folder:
            self.settings.setValue("last_selected_folder", self.current_folder)
            
        if hasattr(self, 'left_splitter') and not getattr(self, 'tree_view_is_minimized', False):
            sizes = self.left_splitter.sizes()
            if len(sizes) > 0 and sizes[0] > 50:
                self.settings.setValue("tree_view_normal_height", sizes[0])
        
        event.accept()

    def toggle_contrast_group_mode(self):
        self.is_contrast_group_mode = self.contrast_group_btn.isChecked()
        if self.is_contrast_group_mode:
            if not getattr(self, 'current_contrast_group', None):
                self.open_contrast_group_manager()
                if not getattr(self, 'current_contrast_group', None):
                    self.contrast_group_btn.setChecked(False)
                    self.is_contrast_group_mode = False
                    return
            self.load_images(self.current_folder)
        else:
            self.exit_contrast_group_mode()

    def exit_contrast_group_mode(self):
        self.is_contrast_group_mode = False
        self.current_contrast_group = None
        if hasattr(self, 'contrast_group_btn'):
            self.contrast_group_btn.setChecked(False)
        self.load_images(self.current_folder)

    def enter_contrast_group_mode(self, group_name):
        self.current_contrast_group = group_name
        self.is_contrast_group_mode = True
        if hasattr(self, 'contrast_group_btn'):
            self.contrast_group_btn.setChecked(True)
        self.load_images(self.current_folder)

    def create_new_contrast_group(self, filenames):
        if not self.current_folder: return
        groups = self.contrast_groups.setdefault(self.current_folder, {})
        idx = 1
        new_name = f"新建对比组{idx:02d}"
        while new_name in groups:
            idx += 1
            new_name = f"新建对比组{idx:02d}"
        groups[new_name] = {f: 0 for f in filenames} 
        self.save_contrast_group_to_db(self.current_folder, new_name)
        self.enter_contrast_group_mode(new_name)

    def add_to_contrast_group(self, filenames):
        if not self.current_folder: return
        groups = self.contrast_groups.get(self.current_folder, {})
        if not groups:
            QMessageBox.information(self, "提示", "当前文件夹没有对比组，请先新建对比组！")
            return
        dialog = GroupSelectDialog(sorted(groups.keys()), "选择对比组 (添加)", self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            group_name = dialog.get_selected_group()
            for f in filenames:
                groups[group_name].setdefault(f, 0) 
            self.save_contrast_group_to_db(self.current_folder, group_name)
            self.enter_contrast_group_mode(group_name)

    def overwrite_to_contrast_group(self, filenames, force_group=None):
        if not self.current_folder: return
        groups = self.contrast_groups.setdefault(self.current_folder, {})
        if force_group:
            group_name = force_group
            groups.setdefault(group_name, {}) 
        else:
            if not groups:
                QMessageBox.information(self, "提示", "当前文件夹没有对比组，请先新建对比组！")
                return
            dialog = GroupSelectDialog(sorted(groups.keys()), "选择对比组 (覆盖)", self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                group_name = dialog.get_selected_group()
            else:
                return
        locked_items = {f: 1 for f, is_locked in groups[group_name].items() if is_locked == 1}
        groups[group_name] = {**locked_items} 
        for f in filenames:
            if f not in groups[group_name]:
                groups[group_name][f] = 0 
        self.save_contrast_group_to_db(self.current_folder, group_name)
        self.enter_contrast_group_mode(group_name)

    def toggle_item_lock(self, filename, lock_status, refresh=True):
        if not self.current_folder or not self.current_contrast_group: return
        groups = self.contrast_groups.get(self.current_folder, {})
        if self.current_contrast_group in groups:
            group_files = groups[self.current_contrast_group]
            if filename in group_files:
                group_files[filename] = lock_status
                self.save_contrast_group_to_db(self.current_folder, self.current_contrast_group)
                if refresh:
                    self.load_images(self.current_folder) 

    def remove_from_contrast_group(self, filename, refresh=True):
        if not self.current_folder or not self.current_contrast_group: return
        groups = self.contrast_groups.get(self.current_folder, {})
        if self.current_contrast_group in groups:
            group_files = groups[self.current_contrast_group]
            if group_files.get(filename) == 1:
                QMessageBox.warning(self, "被拒绝", f"图片已被锁定保护，无法从对比组移除！\n请先右键解锁。")
                return
            if filename in group_files:
                del group_files[filename]
                self.save_contrast_group_to_db(self.current_folder, self.current_contrast_group)
                if refresh:
                    self.load_images(self.current_folder)

    def open_contrast_group_manager(self):
        if not self.current_folder: return
        dialog = GroupManagerDialog(self, self)
        dialog.groupSelected.connect(self.enter_contrast_group_mode)
        dialog.exec()

    def save_contrast_group_to_db(self, folder_path, group_name):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('DELETE FROM contrast_groups WHERE folder_path = ? AND group_name = ?', (folder_path, group_name))
        
        files_dict = self.contrast_groups.get(folder_path, {}).get(group_name, {})
        for idx, (f, is_locked) in enumerate(files_dict.items()):
            cursor.execute('INSERT INTO contrast_groups (folder_path, group_name, file_name, is_locked, sort_order) VALUES (?, ?, ?, ?, ?)', 
                           (folder_path, group_name, f, is_locked, idx))
        self.db_conn.commit()

    def rename_contrast_group_in_db(self, folder_path, old_name, new_name):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('UPDATE contrast_groups SET group_name = ? WHERE folder_path = ? AND group_name = ?', (new_name, folder_path, old_name))
        self.db_conn.commit()

    def delete_contrast_group_from_db(self, folder_path, group_name):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('DELETE FROM contrast_groups WHERE folder_path = ? AND group_name = ?', (folder_path, group_name))
        self.db_conn.commit()

    def remove_file_from_db_records(self, folder_path, file_name):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        cursor.execute('DELETE FROM scores WHERE folder_path = ? AND file_name = ?', (folder_path, file_name))
        cursor.execute('DELETE FROM contrast_groups WHERE folder_path = ? AND file_name = ?', (folder_path, file_name))
        
        cursor.execute('DELETE FROM precise_images WHERE folder_path = ? AND file_name = ?', (folder_path, file_name))
        cursor.execute('DELETE FROM best_lora_images WHERE folder_path = ? AND file_name = ?', (folder_path, file_name))
        
        self.db_conn.commit()
        
        if folder_path in self.folder_states and file_name in self.folder_states[folder_path]:
            del self.folder_states[folder_path][file_name]

        if folder_path in getattr(self, 'precise_images', {}) and file_name in self.precise_images[folder_path]:
            self.precise_images[folder_path].remove(file_name)
            
        if folder_path in getattr(self, 'best_lora_images', {}):
            loras_to_remove = [lora for lora, fname in self.best_lora_images[folder_path].items() if fname == file_name]
            for lora in loras_to_remove:
                del self.best_lora_images[folder_path][lora]
            
        backup = getattr(self, 'backup_folder_states', None)
        if backup is not None and file_name in backup:
            del backup[file_name]
            
        if folder_path in getattr(self, 'contrast_groups', {}):
            for gname in self.contrast_groups[folder_path]:
                if file_name in self.contrast_groups[folder_path][gname]:
                    del self.contrast_groups[folder_path][gname][file_name]

    def get_lora_combo_record(self, folder_path):
        if not hasattr(self, 'db_conn'): return [None]*7
        cursor = self.db_conn.cursor()
        cursor.execute('SELECT slot1, slot2, slot3, slot4, slot5, slot6, slot7 FROM folder_lora_combo WHERE folder_path = ?', (folder_path,))
        row = cursor.fetchone()
        if row:
            return list(row)
        return [None]*7

    def save_lora_combo_record(self, folder_path, combo_list):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        while len(combo_list) < 7:
            combo_list.append(None)
        combo_list = combo_list[:7]
        cursor.execute('''
            REPLACE INTO folder_lora_combo (folder_path, slot1, slot2, slot3, slot4, slot5, slot6, slot7)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (folder_path, *combo_list))
        self.db_conn.commit()
    def refresh_single_lora_display(self):
        if hasattr(self, 'single_lora_btn') and self.single_lora_btn.isChecked():
            selected_items = self.single_lora_list.selectedItems()
            if selected_items:
                self.on_single_lora_clicked(selected_items[0])
            else:
                self.list_widget.clear()

    def toggle_single_lora_mode(self):
        if self.single_lora_btn.isChecked():
            if hasattr(self, 'compare_btn') and self.compare_btn.isChecked():
                self.compare_btn.setChecked(False)
                self.toggle_compare_mode()
           
            if hasattr(self, 'group_lora_btn') and self.group_lora_btn.isChecked():
                self.group_lora_btn.setChecked(False)
                self.group_by_lora()
            if hasattr(self, 'contrast_group_btn') and self.contrast_group_btn.isChecked():
                self.contrast_group_btn.setChecked(False)
                self.toggle_contrast_group_mode()
               
            self.single_lora_container.show()
            self.load_single_lora_list()
        else:
            self.single_lora_container.hide()
            self.load_images(self.current_folder)

    def load_single_lora_list(self):
        self.single_lora_list.clear()
        folder = self.current_folder
        if not folder or not os.path.exists(folder): return

        lora_mtimes = {}
        states = self.folder_states.get(folder, {})
        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
        
        for f in files:
            path = os.path.join(folder, f)
            if states.get(f, 0) == -1: continue       
            mtime = os.path.getmtime(path)
            for n, w in self._get_image_loras(path):
                if n not in lora_mtimes or mtime > lora_mtimes[n]:
                    lora_mtimes[n] = mtime
                    
        sorted_loras = sorted(lora_mtimes.keys(), key=lambda x: lora_mtimes[x])
        
        custom_order = self.get_folder_lora_order(folder)
        if custom_order:
            order_dict = {name: i for i, name in enumerate(custom_order)}
            sorted_loras.sort(key=lambda x: order_dict.get(x, 999999))
            
        for lora in sorted_loras:
            thumb_path = self.get_lora_thumb_from_db(lora)
            if thumb_path and os.path.exists(thumb_path):
                pixmap = QPixmap(thumb_path).scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                icon = QIcon(pixmap)
            else:
                pix = QPixmap(60, 60)
                pix.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pix)
                painter.setFont(QFont("Segoe UI Emoji", 30))
                painter.setPen(QColor("#9E9E9E"))
                painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "📦")
                painter.end()
                icon = QIcon(pix)
                
            item = QListWidgetItem(icon, lora)
            
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.single_lora_list.addItem(item)

    def _get_image_seed(self, path):
        try:
            from PIL import Image
            with Image.open(path) as img:
                info = img.info
                params = info.get("parameters", "")
                if "Seed: " in params:
                    import re
                    match = re.search(r'Seed:\s*(\d+)', params)
                    if match:
                        return match.group(1)
        except:
            pass
        return "Unknown"

    def on_single_lora_clicked(self, item):
        target_lora = item.text()
        
        target_folders = []
        if hasattr(self, 'single_lora_global_btn') and self.single_lora_global_btn.isChecked():
            target_folders = list(self.folder_states.keys())
            if self.current_folder and self.current_folder not in target_folders:
                target_folders.append(self.current_folder)
        else:
            if self.current_folder and os.path.exists(self.current_folder):
                target_folders = [self.current_folder]
        
        if not target_folders: return

        valid_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
        
        grouped_data = {}

        for folder in target_folders:
            if not os.path.exists(folder): continue
            files = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in valid_exts]
            
            states = self.folder_states.get(folder, {})
            
            matched_images = []
            for f in files:
                if states.get(f, 0) == -1:
                    continue
                
                path = os.path.join(folder, f)
                
                if not os.path.exists(path):
                    continue
                
                loras = self._get_image_loras(path)
                
                if len(loras) == 1 and loras[0][0] == target_lora:
                    try:
                        weight = float(loras[0][1])
                    except:
                        weight = 0.0
                        
                    seed = self._get_image_seed(path)
                    matched_images.append({
                        "file": f,
                        "path": path,
                        "weight": weight,
                        "seed": seed
                    })
            
            if matched_images:
                grouped_data[folder] = {}
                for img in matched_images:
                    seed = img["seed"]
                    if seed not in grouped_data[folder]:
                        grouped_data[folder][seed] = []
                    grouped_data[folder][seed].append(img)
        
        self.list_widget.clear()
        thumb_size = int(800 * (self.thumb_percent / 100.0))
        self.list_widget.setIconSize(QSize(thumb_size, thumb_size))
        
        for folder_path, seeds_dict in grouped_data.items():
            states = self.folder_states.get(folder_path, {})
            
            folder_header = QListWidgetItem(f"📁 所在文件夹: {folder_path} 📁")
            folder_header.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            folder_header.setFont(QFont("Microsoft YaHei", 14, QFont.Weight.Bold))
            folder_header.setBackground(QBrush(QColor(60, 60, 60)))           
            folder_header.setForeground(QBrush(QColor("#00BCD4")))        
            folder_header.setData(Qt.ItemDataRole.UserRole + 6, True)                    
            folder_header.setFlags(folder_header.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
            self.list_widget.addItem(folder_header)
            
            sorted_seeds = sorted(list(seeds_dict.keys()), key=lambda s: len(seeds_dict[s]), reverse=True)
            
            for seed in sorted_seeds:
                img_count = len(seeds_dict[seed])
                header_item = QListWidgetItem(f"🌱 种子区块 (Seed: {seed}) - 共 {img_count} 张")
                header_item.setFont(QFont("Microsoft YaHei", 12, QFont.Weight.Bold))
                header_item.setForeground(QBrush(QColor("#E91E63")))
                header_item.setData(Qt.ItemDataRole.UserRole + 6, True) 
                header_item.setFlags(header_item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
                self.list_widget.addItem(header_item)
                
                images = seeds_dict[seed]
                images.sort(key=lambda x: x["weight"])
                 
                for index, img in enumerate(images):
                    file_name = img["file"]
                    path = img["path"]
                    weight = img["weight"]
                     
                    pixmap = QPixmap(path)
                    if not pixmap.isNull():
                        scaled_pixmap = pixmap.scaled(
                            thumb_size, thumb_size, 
                            Qt.AspectRatioMode.KeepAspectRatio, 
                            Qt.TransformationMode.SmoothTransformation
                        )
                         
                        state = states.get(file_name, 0)
                        painter = QPainter(scaled_pixmap)
                        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                        if state > 0:
                            painter.setBrush(QBrush(QColor("#4CAF50")))
                            painter.setPen(Qt.PenStyle.NoPen)
                            cx = scaled_pixmap.width() - 15
                            cy = 15
                            painter.drawEllipse(cx - 10, cy - 10, 20, 20)
                            painter.setPen(QColor("white"))
                            painter.setFont(QFont("Arial", 10, QFont.Weight.Bold))
                            painter.drawText(QRect(cx - 10, cy - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, str(state))
                        elif state == -1:
                            painter.setBrush(QBrush(QColor(0, 0, 0, 160)))
                            painter.setPen(Qt.PenStyle.NoPen)
                            painter.drawRect(scaled_pixmap.rect())
                            pen = QPen(QColor("#F44336"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                            painter.setPen(pen)
                            c_x, c_y = scaled_pixmap.width() // 2, scaled_pixmap.height() // 2
                            s_size = min(30, c_x - 10)
                            painter.drawLine(c_x - s_size, c_y - s_size, c_x + s_size, c_y + s_size)
                            painter.drawLine(c_x + s_size, c_y - s_size, c_x - s_size, c_y + s_size)
                        painter.end()
                        icon = QIcon(scaled_pixmap)
                    else:
                        icon = QIcon()
                        state = 0
                    
                    display_name = f"NO.{index + 1:03d}"
                    item = QListWidgetItem(icon, f"{display_name}\n权重: {weight}")
                    item.setToolTip(file_name)
                    item.setData(Qt.ItemDataRole.UserRole, path)
                    if state == -1:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
                    
                    self.list_widget.addItem(item)
                    
                spacer_item = QListWidgetItem()
                spacer_item.setData(Qt.ItemDataRole.UserRole + 7, True)
                spacer_item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list_widget.addItem(spacer_item)
                
        viewport_width = self.list_widget.viewport().width() - 25
        
        for i in range(self.list_widget.count()):
            list_item = self.list_widget.item(i)
            if list_item.data(Qt.ItemDataRole.UserRole + 6):         
                list_item.setSizeHint(QSize(viewport_width, 40))
            elif list_item.data(Qt.ItemDataRole.UserRole + 7):         
                list_item.setSizeHint(QSize(viewport_width, 2))
                
        self.list_widget.doItemsLayout()
    def export_best_params(self):
        if not self.current_folder: return
        
        all_loras = []
        for i in range(self.single_lora_list.count()):
            all_loras.append(self.single_lora_list.item(i).text())
            
        if not all_loras:
            QMessageBox.warning(self, "提示", "当前没有可导出的 Lora！")
            return
            
        best_dict = getattr(self, 'best_lora_images', {}).get(self.current_folder, {})
        
        missing_loras = [lora for lora in all_loras if lora not in best_dict]
        if missing_loras:
            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle("无法导出")
            msg_box.setText(f"当前文件夹还有 {len(missing_loras)} 个 Lora 未设置最优图！")
            
            missing_text = "未设置最优图的完整的 Lora 列表:\n" + '\n'.join(missing_loras)
            msg_box.setDetailedText(missing_text)
            
            msg_box.exec()
            return
            
        export_data = {}
        for lora_name, file_name in best_dict.items():
            path = os.path.join(self.current_folder, file_name)
            weight = 0.8      
            if os.path.exists(path):
                loras = self._get_image_loras(path)
                for n, w in loras:
                    if n == lora_name:
                        try:
                            weight = float(w)
                        except:
                            weight = str(w)
                        break
            export_data[lora_name] = weight
            
        filepath, _ = QFileDialog.getSaveFileName(self, "导出最优参数", "best_lora_params.json", "JSON Files (*.json)")
        if filepath:
            try:
                import json
                with open(filepath, 'w', encoding='utf-8') as f:
                    json.dump(export_data, f, ensure_ascii=False, indent=4)
                QMessageBox.information(self, "成功", "所有 Lora 的最优参数导出成功！")
            except Exception as e:
                QMessageBox.warning(self, "错误", f"导出失败: {e}")
    # --- 新增：便签功能核心函数 ---
    def toggle_notes_display(self, checked):
        if checked:
            self.notes_switch_label.setText("开启便签") # 绿色时显示开启
            self.notes_switch_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            self.notes_overlay.show()
            # 确保悬浮窗置于顶层并刷新布局
            self.notes_overlay.raise_()
            self.update_notes_overlay_pos()
        else:
            self.notes_switch_label.setText("关闭便签") # 红色时显示关闭
            self.notes_switch_label.setStyleSheet("color: #F44336; font-weight: bold;")
            self.notes_overlay.hide()

    def update_notes_overlay_pos(self):
        if hasattr(self, 'notes_overlay') and hasattr(self, 'scroll_area'):
            self.notes_overlay.adjustSize()
            # 定位到预览图区域右上角
            self.notes_overlay.move(self.scroll_area.width() - self.notes_overlay.width() - 20, 10)

    def init_notes_db(self):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        # 【修改点】将表名改为 image_notes_v2 避开历史旧表冲突
        cursor.execute('''CREATE TABLE IF NOT EXISTS image_notes_v2 
                          (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                           file_path TEXT, 
                           note_text TEXT)''')
        self.db_conn.commit()

    def load_image_notes(self, file_path):
        # 刷新视图清理旧的便签挂载
        while self.notes_overlay_layout.count():
            item = self.notes_overlay_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
                
        if not hasattr(self, 'db_conn'): return
        self.init_notes_db()
        cursor = self.db_conn.cursor()
        # 【修改点】表名改为 image_notes_v2
        cursor.execute('SELECT id, note_text FROM image_notes_v2 WHERE file_path = ?', (file_path,))
        for row in cursor.fetchall():
            note_id, text = row
            self.create_note_widget(note_id, text, file_path)
        QTimer.singleShot(50, self.update_notes_overlay_pos)

    def add_image_note(self, item):
        file_path = item.data(Qt.ItemDataRole.UserRole)
        if not file_path: return
        text, ok = QInputDialog.getText(self, "添加便签", "请输入便签内容:")
        if ok and text.strip():
            self.init_notes_db()
            cursor = self.db_conn.cursor()
            cursor.execute('INSERT INTO image_notes_v2 (file_path, note_text) VALUES (?, ?)', (file_path, text.strip()))
            self.db_conn.commit()
            note_id = cursor.lastrowid
            
            # 若当前正在预览这张图则同步显示
            if getattr(self, 'current_preview_file_path', None) == file_path:
                self.create_note_widget(note_id, text.strip(), file_path)
                # 修复：如果开关已开启，强制刷新显示并调整位置
                if self.notes_switch.isChecked():
                    self.notes_overlay.show()
                    self.notes_overlay.raise_()
                    # 延迟一瞬等待布局生效后调整位置
                    QTimer.singleShot(10, self.update_notes_overlay_pos)
                
            QMessageBox.information(self, "成功", "便签添加成功！")

    def create_note_widget(self, note_id, text, file_path):
        widget = NoteWidget(note_id, text)
        widget.deleted.connect(lambda w=widget, fp=file_path: self.delete_note_widget(w, fp))
        widget.edited.connect(lambda w=widget, t=text, fp=file_path: self.edit_note_widget(w, t, fp))
        self.notes_overlay_layout.addWidget(widget)

    def delete_note_widget(self, widget, file_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        # 【修改点】表名改为 image_notes_v2
        cursor.execute('DELETE FROM image_notes_v2 WHERE id = ?', (widget.note_id,))
        self.db_conn.commit()
        widget.deleteLater()
        QTimer.singleShot(50, self.update_notes_overlay_pos)

    def edit_note_widget(self, widget, new_text, file_path):
        if not hasattr(self, 'db_conn'): return
        cursor = self.db_conn.cursor()
        # 【修改点】表名改为 image_notes_v2
        cursor.execute('UPDATE image_notes_v2 SET note_text = ? WHERE id = ?', (new_text, widget.note_id))
        self.db_conn.commit()
        QTimer.singleShot(50, self.update_notes_overlay_pos)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = ImageManagerApp()
    window.show()
    sys.exit(app.exec())