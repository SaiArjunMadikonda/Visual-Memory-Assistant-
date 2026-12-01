# Sources and credits

The detector's COCO labels, letterboxing, output decoding and box-overlap logic are adapted from [dsh-vision's YOLOv8 detector](https://github.com/TJ-Marco/dsh-vision/blob/main/app/vision/object_detection.py). Copyright 2026 dsh-vision contributors. Its [MIT license](licenses/dsh-vision-MIT.txt) is included. This edition uses a CPU ONNX Runtime session and applies non-maximum suppression per class so overlapping categories can both survive.

The pretrained detector is [Ultralytics YOLOv8n](https://huggingface.co/Ultralytics/YOLOv8). Ultralytics lists AGPL-3.0 and offers a separate enterprise license. The launcher downloads a [YOLOv8n ONNX export](https://huggingface.co/webml/yolov8n/blob/main/onnx/yolov8n.onnx) and verifies SHA-256 against the published file. Model weights are separate from this source folder. [Ultralytics licensing](https://www.ultralytics.com/license)

The seven-second demo combines two CC0 photographs from scikit-image. *Coffee* is by Rachel Michetti, courtesy of Pikolo Espresso Bar. *Chelsea* is by Stefan van der Walt. The final second is a neutral frame. [Photograph credits](https://scikit-image.org/docs/stable/api/skimage.data.html)

The eight-second tracking demo moves two copies of the same *Coffee* photograph across the frame.
