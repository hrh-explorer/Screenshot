#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
桌面截图工具 - 完整功能版本
支持快捷键触发、区域选择、编辑标注、多屏幕等功能
"""

import sys
import os

from datetime import datetime
import math
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                            QHBoxLayout, QPushButton, QLabel, QGraphicsScene,
                            QGraphicsView, QGraphicsRectItem, QGraphicsLineItem,
                            QGraphicsEllipseItem, QMenu, QAction, QSystemTrayIcon,
                            QFileDialog, QMessageBox)
from PyQt5.QtCore import Qt, QTimer, QPoint, QRect, QSize, pyqtSignal, QThread, QPointF, QRectF
from PyQt5.QtGui import (QPixmap, QScreen, QPainter, QColor, QPen, QBrush,
                        QCursor, QIcon, QKeySequence, QImage, QPolygonF)
import win32api
import win32con
import threading

# 全局常量
MIN_SELECTION_SIZE = 10
MAX_HISTORY = 10
MASK_COLOR = QColor(0, 0, 0, 120)  # 半透明遮罩
SELECTION_COLOR = QColor(0, 174, 255)  # 天蓝色
HIGHLIGHT_COLOR = QColor(0, 174, 255, 50)
CONTROL_POINT_SIZE = 8


class HotkeyThread(QThread):
    """热键监听线程"""
    hotkey_triggered = pyqtSignal()

    def run(self):
        """运行热键监听"""
        try:
            import keyboard
            keyboard.add_hotkey('ctrl+alt+a', self.hotkey_triggered.emit)
            keyboard.wait()
        except Exception as e:
            print(f"热键监听错误: {e}")


class SelectionWidget(QWidget):
    """截图选择区域界面"""
    selection_confirmed = pyqtSignal(QRect)

    def __init__(self, screen_geometry, screen_pixmap=None):
        super().__init__()
        self.screen_geometry = screen_geometry
        self.screen_pixmap = screen_pixmap  # 全屏截图，用于冻结视觉效果
        self.init_ui()
        self.selection_start = None
        self.selection_end = None
        self.selection_rect = None
        self.dragging = False
        self.resizing = False
        self.resize_point = None
        self.drag_offset = None
        
        # 工具栏相关
        self.toolbar_buttons = None
        self.mouse_release_pos = None
        
        # 绘画相关
        self.current_tool = None  # 'arrow', 'rectangle'
        self.drawing = False
        self.drawing_start = None
        self.current_annotation = None
        self.annotations = []  # 存储所有标注

    def init_ui(self):
        """初始化UI"""
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setGeometry(self.screen_geometry)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)

    def paintEvent(self, event):
        """绘制事件"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # 绘制全屏截图（冻结视觉效果）
        if self.screen_pixmap:
            painter.drawPixmap(0, 0, self.screen_pixmap)
        else:
            # 没有截图时，绘制半透明遮罩
            painter.fillRect(self.rect(), MASK_COLOR)

        # 绘制选择区域
        if self.selection_rect:
            # 绘制选择边框
            pen = QPen(SELECTION_COLOR, 2)
            pen.setStyle(Qt.SolidLine)
            painter.setPen(pen)
            painter.drawRect(self.selection_rect)

            # 绘制所有标注（相对于选区位置）
            painter.save()
            painter.translate(self.selection_rect.topLeft())
            for annotation in self.annotations:
                if annotation['type'] == 'arrow':
                    self.draw_arrow(painter, annotation)
                elif annotation['type'] == 'rectangle':
                    self.draw_rectangle(painter, annotation)
            # 绘制正在绘制的标注
            if self.current_annotation:
                if self.current_tool == 'arrow':
                    self.draw_arrow(painter, self.current_annotation)
                elif self.current_tool == 'rectangle':
                    self.draw_rectangle(painter, self.current_annotation)
            painter.restore()

            # 绘制8个控制点
            self.draw_control_points(painter)
        
        # 绘制工具栏
        if self.toolbar_buttons:
            self.draw_toolbar(painter)

    def draw_control_points(self, painter):
        """绘制8个控制点"""
        points = self.get_control_points()
        pen = QPen(Qt.white, 2)
        painter.setPen(pen)
        painter.setBrush(QBrush(SELECTION_COLOR))

        for point in points:
            rect = QRect(point.x() - CONTROL_POINT_SIZE // 2,
                        point.y() - CONTROL_POINT_SIZE // 2,
                        CONTROL_POINT_SIZE, CONTROL_POINT_SIZE)
            painter.drawEllipse(rect)

    def get_control_points(self):
        """获取8个控制点位置"""
        if not self.selection_rect:
            return []
        
        rect = self.selection_rect
        return [
            QPoint(rect.left(), rect.top()),              # 左上
            QPoint(rect.right(), rect.top()),             # 右上
            QPoint(rect.left(), rect.bottom()),           # 左下
            QPoint(rect.right(), rect.bottom()),          # 右下
            QPoint(rect.center().x(), rect.top()),        # 上中
            QPoint(rect.center().x(), rect.bottom()),     # 下中
            QPoint(rect.left(), rect.center().y()),       # 左中
            QPoint(rect.right(), rect.center().y())       # 右中
        ]

    def get_resize_point(self, pos):
        """判断鼠标在哪个控制点上"""
        if not self.selection_rect:
            return None
        
        points = self.get_control_points()
        for i, point in enumerate(points):
            if (pos.x() >= point.x() - CONTROL_POINT_SIZE and 
                pos.x() <= point.x() + CONTROL_POINT_SIZE and
                pos.y() >= point.y() - CONTROL_POINT_SIZE and 
                pos.y() <= point.y() + CONTROL_POINT_SIZE):
                return i
        return None

    def mousePressEvent(self, event):
        """鼠标按下事件"""
        if event.button() == Qt.LeftButton:
            # 检查是否点击工具栏
            if self.toolbar_buttons:
                for btn in self.toolbar_buttons:
                    if btn['rect'].contains(event.pos()):
                        return
            
            if self.selection_rect:
                # 检查是否点击在控制点上
                resize_point = self.get_resize_point(event.pos())
                if resize_point is not None:
                    self.resizing = True
                    self.resize_point = resize_point
                    return
                # 检查是否在选择区域内
                if self.selection_rect.contains(event.pos()):
                    # 如果当前有绘画工具，开始绘画
                    if self.current_tool:
                        self.drawing = True
                        self.drawing_start = event.pos() - self.selection_rect.topLeft()
                        return
                    # 否则拖动选区
                    self.dragging = True
                    self.drag_offset = event.pos() - self.selection_rect.topLeft()
                    return
                # 点击在选择区域外，重新开始选择
                self.selection_start = event.pos()
                self.selection_rect = None
                self.toolbar_buttons = None
                # 清空标注
                self.annotations.clear()
                self.current_tool = None
            else:
                self.selection_start = event.pos()
        elif event.button() == Qt.RightButton:
            self.cancel_selection()
        self.update()

    def mouseMoveEvent(self, event):
        """鼠标移动事件"""
        if self.drawing and self.drawing_start and self.selection_rect:
            # 绘制标注
            pos = event.pos() - self.selection_rect.topLeft()
            if self.current_tool == 'arrow':
                self.current_annotation = {
                    'type': 'arrow',
                    'start': self.drawing_start,
                    'end': pos
                }
            elif self.current_tool == 'rectangle':
                self.current_annotation = {
                    'type': 'rectangle',
                    'start': self.drawing_start,
                    'end': pos
                }
            self.update()
        elif self.dragging and self.selection_rect:
            # 拖动选择区域
            new_pos = event.pos() - self.drag_offset
            self.selection_rect.moveTopLeft(new_pos)
            self.update_cursor(event.pos())
            # 更新工具栏位置
            if self.toolbar_buttons:
                self.update_toolbar_position()
        elif self.resizing and self.selection_rect:
            # 调整选择区域大小
            self.resize_selection(event.pos())
        elif self.selection_start:
            # 创建新选择区域
            self.selection_end = event.pos()
            x = min(self.selection_start.x(), self.selection_end.x())
            y = min(self.selection_start.y(), self.selection_end.y())
            width = abs(self.selection_end.x() - self.selection_start.x())
            height = abs(self.selection_end.y() - self.selection_start.y())
            self.selection_rect = QRect(x, y, width, height)
        else:
            self.update_cursor(event.pos())
        
        # 更新工具栏按钮悬停状态
        if self.toolbar_buttons:
            for btn in self.toolbar_buttons:
                btn['hover'] = btn['rect'].contains(event.pos())
        
        self.update()

    def mouseReleaseEvent(self, event):
        """鼠标释放事件"""
        if event.button() == Qt.LeftButton:
            if self.drawing:
                # 结束绘画，保存标注
                if self.current_annotation:
                    self.annotations.append(self.current_annotation.copy())
                self.drawing = False
                self.current_annotation = None
                self.update()
            elif self.dragging:
                self.dragging = False
                self.drag_offset = None
            elif self.resizing:
                self.resizing = False
                self.resize_point = None
            elif self.selection_rect and not self.selection_start:
                # 结束拖动或调整，不处理
                pass
            elif self.selection_start:
                self.selection_end = event.pos()
                self.mouse_release_pos = event.pos()
                self.finalize_selection()

            # 检查是否点击工具栏按钮
            if self.toolbar_buttons:
                for btn in self.toolbar_buttons:
                    if btn['rect'].contains(event.pos()):
                        btn['callback']()
                        self.update()
                        break

    def update_cursor(self, pos):
        """更新鼠标光标"""
        # 如果当前有绘画工具，使用十字光标
        if self.current_tool:
            self.setCursor(Qt.CrossCursor)
            return
        
        if self.selection_rect:
            resize_point = self.get_resize_point(pos)
            if resize_point is not None:
                # 设置调整大小的光标
                cursors = [Qt.SizeFDiagCursor, Qt.SizeBDiagCursor, Qt.SizeBDiagCursor, Qt.SizeFDiagCursor,
                          Qt.SizeVerCursor, Qt.SizeVerCursor, Qt.SizeHorCursor, Qt.SizeHorCursor]
                self.setCursor(cursors[resize_point])
                return
            elif self.selection_rect.contains(pos):
                self.setCursor(Qt.SizeAllCursor)
                return
        self.setCursor(Qt.CrossCursor)

    def resize_selection(self, pos):
        """调整选择区域大小"""
        if not self.selection_rect:
            return
        
        rect = self.selection_rect
        # 控制点顺序：左上(0),右上(1),左下(2),右下(3),上中(4),下中(5),左中(6),右中(7)
        if self.resize_point == 0:  # 左上
            rect.setTopLeft(pos)
        elif self.resize_point == 1:  # 右上
            rect.setTopRight(pos)
        elif self.resize_point == 2:  # 左下
            rect.setBottomLeft(pos)
        elif self.resize_point == 3:  # 右下
            rect.setBottomRight(pos)
        elif self.resize_point == 4:  # 上中
            rect.setTop(pos.y())
        elif self.resize_point == 5:  # 下中
            rect.setBottom(pos.y())
        elif self.resize_point == 6:  # 左中
            rect.setLeft(pos.x())
        elif self.resize_point == 7:  # 右中
            rect.setRight(pos.x())

        # 规范化矩形
        self.selection_rect = rect.normalized()
        
        # 更新工具栏位置
        if self.toolbar_buttons:
            self.update_toolbar_position()

    def finalize_selection(self):
        """确认选择区域"""
        if self.selection_rect:
            width = self.selection_rect.width()
            height = self.selection_rect.height()
            if width < MIN_SELECTION_SIZE or height < MIN_SELECTION_SIZE:
                self.cancel_selection()
            else:
                # 清除选择起始点，避免鼠标移动时继续更新选区
                self.selection_start = None
                self.selection_end = None
                # 创建工具栏，位置在鼠标松开的位置
                self.create_toolbar()
                # 发送确认信号
                self.selection_confirmed.emit(self.selection_rect)

    def create_toolbar(self):
        """创建工具栏按钮"""
        if not self.selection_rect:
            return
        
        btn_height = 40
        btn_width = 40
        spacing = 8
        margin = 10
        
        # 计算工具栏总宽度
        toolbar_width = btn_width * 3 + spacing * 2 + margin * 2
        
        # 工具栏右上角跟随选区右下角
        toolbar_x = self.selection_rect.right() - toolbar_width + margin
        toolbar_y = self.selection_rect.bottom() + 10
        
        # 确保工具栏在屏幕范围内
        if toolbar_x < 0:
            toolbar_x = 10
        if toolbar_x + toolbar_width > self.width():
            toolbar_x = self.width() - toolbar_width - 10
        if toolbar_y + btn_height + margin * 2 > self.height():
            toolbar_y = self.selection_rect.top() - btn_height - margin * 2 - 10
            if toolbar_y < 0:
                toolbar_y = 10
        
        self.toolbar_buttons = [
            {
                'icon': '📍',
                'tooltip': '箭头',
                'rect': QRect(toolbar_x + margin, toolbar_y, btn_width, btn_height),
                'action': 'arrow',
                'hover': False,
                'callback': self.set_arrow_tool
            },
            {
                'icon': '⬜',
                'tooltip': '矩形',
                'rect': QRect(toolbar_x + margin + btn_width + spacing, toolbar_y, btn_width, btn_height),
                'action': 'rectangle',
                'hover': False,
                'callback': self.set_rectangle_tool
            },
            {
                'icon': '↶',
                'tooltip': '撤销',
                'rect': QRect(toolbar_x + margin + (btn_width + spacing) * 2, toolbar_y, btn_width, btn_height),
                'action': 'undo',
                'hover': False,
                'callback': self.undo
            },
            {
                'icon': '📋',
                'tooltip': '复制',
                'rect': QRect(toolbar_x + margin + (btn_width + spacing) * 3, toolbar_y, btn_width, btn_height),
                'action': 'copy',
                'hover': False,
                'callback': self.copy_to_clipboard
            },
            {
                'icon': '💾',
                'tooltip': '保存',
                'rect': QRect(toolbar_x + margin + (btn_width + spacing) * 4, toolbar_y, btn_width, btn_height),
                'action': 'save',
                'hover': False,
                'callback': self.save_to_file
            }
        ]

    def update_toolbar_position(self):
        """更新工具栏位置"""
        if not self.toolbar_buttons or not self.selection_rect:
            return
        
        btn_height = 40
        btn_width = 40
        spacing = 8
        margin = 10
        
        # 计算工具栏总宽度
        toolbar_width = btn_width * 5 + spacing * 4 + margin * 2
        
        # 工具栏右上角跟随选区右下角
        toolbar_x = self.selection_rect.right() - toolbar_width + margin
        toolbar_y = self.selection_rect.bottom() + 10
        
        # 确保工具栏在屏幕范围内
        if toolbar_x < 0:
            toolbar_x = 10
        if toolbar_x + toolbar_width > self.width():
            toolbar_x = self.width() - toolbar_width - 10
        if toolbar_y + btn_height + margin * 2 > self.height():
            toolbar_y = self.selection_rect.top() - btn_height - margin * 2 - 10
            if toolbar_y < 0:
                toolbar_y = 10
        
        # 更新所有按钮的位置
        for i, btn in enumerate(self.toolbar_buttons):
            btn['rect'] = QRect(
                toolbar_x + margin + (btn_width + spacing) * i,
                toolbar_y,
                btn_width,
                btn_height
            )

    def draw_toolbar(self, painter):
        """绘制工具栏"""
        if not self.toolbar_buttons:
            return
        
        # 计算工具栏背景
        all_rects = [btn['rect'] for btn in self.toolbar_buttons]
        min_x = min(rect.left() for rect in all_rects)
        min_y = min(rect.top() for rect in all_rects)
        max_x = max(rect.right() for rect in all_rects)
        max_y = max(rect.bottom() for rect in all_rects)
        
        toolbar_bg = QRect(min_x - 5, min_y - 5, max_x - min_x + 10, max_y - min_y + 10)
        
        # 绘制背景
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(44, 62, 80, 240)))
        painter.drawRoundedRect(toolbar_bg, 5, 5)
        
        # 绘制按钮
        for btn in self.toolbar_buttons:
            if btn.get('active', False):
                # 激活状态
                painter.setBrush(QBrush(QColor(52, 152, 219)))
            elif btn['hover']:
                # 悬停状态
                painter.setBrush(QBrush(QColor(52, 152, 219, 180)))
            else:
                # 普通状态
                painter.setBrush(QBrush(QColor(52, 73, 94)))
            
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(btn['rect'], 5, 5)
            
            # 绘制图标
            painter.setPen(Qt.white)
            font = painter.font()
            font.setPointSize(16)
            painter.setFont(font)
            painter.drawText(btn['rect'], Qt.AlignCenter, btn['icon'])

    def set_arrow_tool(self):
        """设置箭头工具"""
        self.current_tool = 'arrow'
        for btn in self.toolbar_buttons:
            btn['active'] = (btn.get('action') == 'arrow')
        self.update()

    def set_rectangle_tool(self):
        """设置矩形工具"""
        self.current_tool = 'rectangle'
        for btn in self.toolbar_buttons:
            btn['active'] = (btn.get('action') == 'rectangle')
        self.update()

    def undo(self):
        """撤销"""
        if self.annotations:
            self.annotations.pop()
            self.update()

    def draw_arrow(self, painter, annotation):
        """绘制箭头"""
        start = annotation['start']
        end = annotation['end']
        
        # 绘制箭头线
        pen = QPen(QColor(255, 0, 0), 3)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawLine(start, end)
        
        # 绘制箭头头部
        arrow_size = 15
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = math.sqrt(dx * dx + dy * dy)
        if length > 0:
            # 计算箭头角度
            angle = math.atan2(dy, dx)
            
            # 箭头的两个翼点
            arrow_p1 = QPointF(end.x() - math.cos(angle - math.pi / 6) * arrow_size,
                              end.y() - math.sin(angle - math.pi / 6) * arrow_size)
            arrow_p2 = QPointF(end.x() - math.cos(angle + math.pi / 6) * arrow_size,
                              end.y() - math.sin(angle + math.pi / 6) * arrow_size)
            
            arrow_polygon = QPolygonF([QPointF(end), arrow_p1, arrow_p2])
            painter.setBrush(QBrush(QColor(255, 0, 0)))
            painter.setPen(Qt.NoPen)
            painter.drawPolygon(arrow_polygon)

    def draw_rectangle(self, painter, annotation):
        """绘制矩形"""
        start = annotation['start']
        end = annotation['end']
        
        x = min(start.x(), end.x())
        y = min(start.y(), end.y())
        width = abs(end.x() - start.x())
        height = abs(end.y() - start.y())
        
        rect = QRectF(x, y, width, height)
        
        pen = QPen(QColor(255, 0, 0), 3)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)

    def copy_to_clipboard(self):
        """复制到剪贴板"""
        if not self.selection_rect:
            return
        
        # 从冻结的全屏图片中截取选区
        if self.screen_pixmap:
            # 计算选区在全屏图片中的位置
            x = self.selection_rect.x() - self.screen_geometry.x()
            y = self.selection_rect.y() - self.screen_geometry.y()
            screenshot_pixmap = self.screen_pixmap.copy(x, y, 
                                                     self.selection_rect.width(), 
                                                     self.selection_rect.height())
        else:
            screenshot_pixmap = self.capture_selected_area()
        
        # 创建包含标注的最终图像
        final_image = QImage(screenshot_pixmap.size(), QImage.Format_ARGB32)
        final_image.fill(QColor(0, 0, 0, 0))
        
        painter = QPainter(final_image)
        painter.drawPixmap(0, 0, screenshot_pixmap)
        
        # 绘制所有标注
        for annotation in self.annotations:
            if annotation['type'] == 'arrow':
                self.draw_arrow(painter, annotation)
            elif annotation['type'] == 'rectangle':
                self.draw_rectangle(painter, annotation)
        
        painter.end()
        
        # 复制到剪贴板
        clipboard = QApplication.clipboard()
        clipboard.setPixmap(QPixmap.fromImage(final_image))
        
        # 取消选区
        self.cancel_selection()

    def save_to_file(self):
        """保存到文件"""
        if not self.selection_rect:
            return
        
        # 从冻结的全屏图片中截取选区
        if self.screen_pixmap:
            # 计算选区在全屏图片中的位置
            x = self.selection_rect.x() - self.screen_geometry.x()
            y = self.selection_rect.y() - self.screen_geometry.y()
            screenshot_pixmap = self.screen_pixmap.copy(x, y, 
                                                     self.selection_rect.width(), 
                                                     self.selection_rect.height())
        else:
            screenshot_pixmap = self.capture_selected_area()
        
        # 创建包含标注的最终图像
        final_image = QImage(screenshot_pixmap.size(), QImage.Format_ARGB32)
        final_image.fill(QColor(0, 0, 0, 0))
        
        painter = QPainter(final_image)
        painter.drawPixmap(0, 0, screenshot_pixmap)
        
        # 绘制所有标注
        for annotation in self.annotations:
            if annotation['type'] == 'arrow':
                self.draw_arrow(painter, annotation)
            elif annotation['type'] == 'rectangle':
                self.draw_rectangle(painter, annotation)
        
        painter.end()
        
        # 选择保存路径
        default_name = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "保存截图", default_name,
            "PNG文件 (*.png);;JPG文件 (*.jpg);;所有文件 (*.*)"
        )
        
        if file_path:
            final_image.save(file_path)
            # 保存成功后取消选区
            self.cancel_selection()

    def capture_selected_area(self):
        """捕获选择区域的截图（从当前屏幕实时捕获）"""
        # 创建空的图像
        combined_pixmap = QPixmap(self.selection_rect.size())
        combined_pixmap.fill(Qt.transparent)
        
        painter = QPainter(combined_pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        
        # 捕获每个屏幕对应的部分
        for screen in QApplication.screens():
            screen_geo = screen.geometry()
            # 计算该屏幕与选择区域的交集
            intersect_rect = screen_geo.intersected(self.selection_rect)
            
            if not intersect_rect.isEmpty():
                # 捕获屏幕截图
                screen_pixmap = screen.grabWindow(0)
                
                # 计算在屏幕上的位置
                screen_x = intersect_rect.x() - screen_geo.x()
                screen_y = intersect_rect.y() - screen_geo.y()
                screen_width = intersect_rect.width()
                screen_height = intersect_rect.height()
                
                # 裁剪需要的部分
                cropped = screen_pixmap.copy(screen_x, screen_y, screen_width, screen_height)
                
                # 绘制到合成图像
                dest_x = intersect_rect.x() - self.selection_rect.x()
                dest_y = intersect_rect.y() - self.selection_rect.y()
                painter.drawPixmap(dest_x, dest_y, cropped)
        
        painter.end()
        return combined_pixmap

    def cancel_selection(self):
        """取消选择"""
        self.selection_start = None
        self.selection_end = None
        self.selection_rect = None
        self.toolbar_buttons = None
        self.annotations.clear()
        self.current_tool = None
        self.current_annotation = None
        self.drawing = False
        self.drawing_start = None
        self.close()  # 关闭窗口，而不是隐藏

    def keyPressEvent(self, event):
        """键盘事件"""
        if event.key() == Qt.Key_Escape:
            self.cancel_selection()


class ScreenshotTool(QMainWindow):
    """截图工具主程序"""
    
    def __init__(self):
        super().__init__()
        self.selection_widget = None
        self.hotkey_thread = None
        self.screens = QApplication.screens()
        self.init_ui()
        self.setup_tray()
        self.setup_hotkey()
        
    def init_ui(self):
        """初始化UI"""
        self.setWindowTitle("截图工具")
        self.setGeometry(100, 100, 400, 300)
        
        # 创建主界面
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        layout = QVBoxLayout(central_widget)
        
        # 标题
        title = QLabel("📸 桌面截图工具")
        title.setStyleSheet("""
            QLabel {
                font-size: 24px;
                font-weight: bold;
                color: #2C3E50;
                padding: 20px;
            }
        """)
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        
        # 说明
        info = QLabel("""
        <h3>使用说明</h3>
        <ul>
            <li>按 <b>Ctrl+Alt+A</b> 开始截图</li>
            <li>拖动鼠标选择截图区域</li>
            <li>支持调整选区大小和位置</li>
            <li>选择完成后可添加标注</li>
            <li>按 <b>ESC</b> 或右键取消</li>
        </ul>
        """)
        info.setStyleSheet("""
            QLabel {
                font-size: 14px;
                color: #34495E;
                padding: 10px;
            }
        """)
        layout.addWidget(info)
        
        # 快捷键提示
        hotkey_hint = QLabel("全局快捷键: Ctrl+Alt+A")
        hotkey_hint.setStyleSheet("""
            QLabel {
                font-size: 16px;
                font-weight: bold;
                color: #E74C3C;
                padding: 20px;
            }
        """)
        hotkey_hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hotkey_hint)
        
        layout.addStretch()
        
        # 最小化到托盘
        self.hide()

    def setup_tray(self):
        """设置系统托盘"""
        # 创建托盘图标
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # 绘制相机图标
        painter.setPen(QPen(Qt.black, 3))
        painter.setBrush(QBrush(QColor(0, 174, 255)))
        painter.drawRoundedRect(10, 10, 44, 35, 5, 5)
        painter.drawEllipse(25, 20, 14, 14)
        painter.drawLine(54, 25, 60, 22)
        painter.drawLine(54, 30, 60, 33)
        painter.end()
        
        icon = QIcon(pixmap)
        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(icon)
        
        # 创建托盘菜单
        tray_menu = QMenu()
        
        screenshot_action = QAction("📸 开始截图 (Ctrl+Alt+A)", self)
        screenshot_action.triggered.connect(self.start_screenshot)
        tray_menu.addAction(screenshot_action)
        
        tray_menu.addSeparator()
        
        quit_action = QAction("❌ 退出", self)
        quit_action.triggered.connect(self.close)
        tray_menu.addAction(quit_action)
        
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.setToolTip("桌面截图工具 - Ctrl+Alt+A")
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()

    def on_tray_activated(self, reason):
        """托盘图标被激活"""
        if reason == QSystemTrayIcon.DoubleClick:
            self.start_screenshot()

    def setup_hotkey(self):
        """设置全局热键"""
        try:
            # 创建并启动热键监听线程
            self.hotkey_thread = HotkeyThread()
            self.hotkey_thread.hotkey_triggered.connect(self.start_screenshot)
            self.hotkey_thread.start()
        except Exception as e:
            print(f"警告: 热键设置失败 - {e}")
            print("提示: 可以使用托盘图标启动截图")

    def start_screenshot(self):
        """开始截图"""
        # 检查是否已经在截图
        if self.selection_widget is not None and not self.selection_widget.isHidden():
            return
        
        # 隐藏主窗口
        self.hide()
        
        # 短暂延迟后截图，确保窗口完全隐藏
        QTimer.singleShot(100, self.capture_screens)

    def capture_screens(self):
        """捕获所有屏幕"""
        # 获取所有屏幕的几何信息
        combined_geometry = QRect()
        for screen in self.screens:
            combined_geometry = combined_geometry.united(screen.geometry())
        
        # 捕获全屏截图作为冻结背景
        combined_pixmap = QPixmap(combined_geometry.size())
        combined_pixmap.fill(Qt.transparent)
        
        painter = QPainter(combined_pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        
        for screen in self.screens:
            screen_geo = screen.geometry()
            screen_pixmap = screen.grabWindow(0)
            
            # 计算在合成图像中的位置
            dest_x = screen_geo.x() - combined_geometry.x()
            dest_y = screen_geo.y() - combined_geometry.y()
            
            painter.drawPixmap(dest_x, dest_y, screen_pixmap)
        
        painter.end()
        
        # 为每个屏幕创建选择窗口，传入全屏截图
        self.selection_widget = SelectionWidget(combined_geometry, combined_pixmap)
        self.selection_widget.selection_confirmed.connect(self.on_selection_confirmed)
        self.selection_widget.show()

    def on_selection_confirmed(self, selection_rect):
        """选择区域确认"""
        # 选区已经固定，工具栏已经在SelectionWidget中创建
        # 不需要额外处理

    def capture_selected_area(self, selection_rect):
        """捕获选择区域的截图"""
        # 创建空的图像
        combined_pixmap = QPixmap(selection_rect.size())
        combined_pixmap.fill(Qt.transparent)
        
        painter = QPainter(combined_pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        
        # 捕获每个屏幕对应的部分
        for screen in self.screens:
            screen_geo = screen.geometry()
            # 计算该屏幕与选择区域的交集
            intersect_rect = screen_geo.intersected(selection_rect)
            
            if not intersect_rect.isEmpty():
                # 捕获屏幕截图
                screen_pixmap = screen.grabWindow(0)
                
                # 计算在屏幕上的位置
                screen_x = intersect_rect.x() - screen_geo.x()
                screen_y = intersect_rect.y() - screen_geo.y()
                screen_width = intersect_rect.width()
                screen_height = intersect_rect.height()
                
                # 裁剪需要的部分
                cropped = screen_pixmap.copy(screen_x, screen_y, screen_width, screen_height)
                
                # 绘制到合成图像
                dest_x = intersect_rect.x() - selection_rect.x()
                dest_y = intersect_rect.y() - selection_rect.y()
                painter.drawPixmap(dest_x, dest_y, cropped)
        
        painter.end()
        return combined_pixmap


    def closeEvent(self, event):
        """关闭事件"""
        # 显示确认对话框
        reply = QMessageBox.question(
            self, '确认退出',
            '确定要退出截图工具吗？',
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.tray_icon.hide()
            
            # 停止热键线程
            if self.hotkey_thread and self.hotkey_thread.isRunning():
                self.hotkey_thread.terminate()
                self.hotkey_thread.wait()
            
            event.accept()
            
            # 释放热键
            try:
                import keyboard
                keyboard.unhook_all_hotkeys()
            except:
                pass
        else:
            event.ignore()


def main():
    """主函数"""
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    
    # 设置应用样式
    app.setStyleSheet("""
        QMainWindow {
            background-color: #ECF0F1;
        }
    """)
    
    # 创建并显示主窗口
    tool = ScreenshotTool()
    
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
