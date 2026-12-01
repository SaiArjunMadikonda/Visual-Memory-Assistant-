"""CPU detector adapted from dsh-vision's YOLOv8 ONNX path (see NOTICE.md)."""
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

_BOX_COORDS = 4
LABELS = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat",
    "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe",
    "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard",
    "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle",
    "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
    "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake",
    "chair", "couch", "potted plant", "bed", "dining table", "toilet", "tv", "laptop",
    "mouse", "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush",
)


class Detector:
    def __init__(self, weights: Path):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(weights), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name

    def predict(self, frame):
        tensor, scale, pad = _letterbox(frame, 640)
        output = self.session.run(None, {self.input_name: tensor})[0]
        boxes, scores, ids = _postprocess_onnx(output, frame.shape[:2], 0.35, scale, pad)
        height, width = frame.shape[:2]
        return [
            (LABELS[int(label)], float(score),
             [float(x1 / width), float(y1 / height), float(x2 / width), float(y2 / height)])
            for (x1, y1, x2, y2), score, label in zip(boxes, scores, ids, strict=True)
        ]


def _letterbox(image: np.ndarray, side: int) -> tuple[np.ndarray, float, tuple[int, int]]:
    """等比缩放并填充到 side×side，返回 (归一化张量, 缩放比, 填充像素)。"""
    height, width = image.shape[:2]
    scale = min(side / height, side / width)
    new_h, new_w = round(height * scale), round(width * scale)
    resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    pad_w, pad_h = side - new_w, side - new_h
    top, bottom = pad_h // 2, pad_h - pad_h // 2
    left, right = pad_w // 2, pad_w - pad_w // 2
    padded = cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))
    # BGR → RGB、HWC → CHW、归一化、加 batch 维
    rgb = padded[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return np.ascontiguousarray(rgb), scale, (left, top)


def _postprocess_onnx(
    output: np.ndarray,
    orig_shape: tuple[int, int],
    min_conf: float,
    scale: float,
    pad: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """YOLOv8 ONNX 输出后处理（纯函数，可单测）。

    :param output: 形状 (1, 4+num_classes, num_anchors)
    :return: (boxes[N,4], scores[N], class_ids[N])，坐标为原图像素 [x1,y1,x2,y2]
    """
    pred = output[0]  # (4+C, A)
    pred = pred.transpose(1, 0)  # (A, 4+C)
    scores_all = pred[:, _BOX_COORDS:]
    class_ids = scores_all.argmax(axis=1)
    scores = scores_all[np.arange(len(pred)), class_ids]

    keep = scores >= min_conf
    pred, scores, class_ids = pred[keep], scores[keep], class_ids[keep]
    if len(pred) == 0:
        return np.empty((0, 4)), np.empty(0), np.empty(0, dtype=int)

    # YOLOv8 输出为 cx,cy,w,h → 转 x1,y1,x2,y2 并映射回原图
    cx, cy, w, h = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
    boxes = np.stack(
        [
            (cx - w / 2 - pad[0]) / scale,
            (cy - h / 2 - pad[1]) / scale,
            (cx + w / 2 - pad[0]) / scale,
            (cy + h / 2 - pad[1]) / scale,
        ],
        axis=1,
    )

    # NMS（按置信度降序，IoU 阈值 0.45）
    order = np.argsort(-scores)
    keep_idx: list[int] = []
    while order.size > 0:
        first = order[0]
        keep_idx.append(int(first))
        rest = order[1:]
        if rest.size == 0:
            break
        ious = box_iou(boxes[first], boxes[rest])
        order = rest[(class_ids[rest] != class_ids[first]) | (ious < 0.45)]
    boxes = boxes[keep_idx]
    scores = scores[keep_idx]
    class_ids = class_ids[keep_idx]

    # 裁剪到原图范围
    height, width = orig_shape
    boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, width)
    boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, height)
    return boxes, scores, class_ids


def box_iou(box_a: np.ndarray, boxes_b: np.ndarray) -> np.ndarray:
    """单个框与一组框的 IoU。"""
    x1 = np.maximum(box_a[0], boxes_b[:, 0])
    y1 = np.maximum(box_a[1], boxes_b[:, 1])
    x2 = np.minimum(box_a[2], boxes_b[:, 2])
    y2 = np.minimum(box_a[3], boxes_b[:, 3])
    inter = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    area_a = (box_a[2] - box_a[0]) * (box_a[3] - box_a[1])
    area_b = (boxes_b[:, 2] - boxes_b[:, 0]) * (boxes_b[:, 3] - boxes_b[:, 1])
    return inter / np.maximum(area_a + area_b - inter, 1e-9)
