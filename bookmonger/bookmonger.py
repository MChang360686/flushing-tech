import cv2
import sqlite3
import time


def check_opencv_ver() -> None:
    print(cv2.__version__)

def connect_camera(camera_num: int) -> int:
    '''
    Connect to camera 0, 1, 2, etc.
    '''
    cam = cv2.VideoCapture(0)

def cleanup() -> None:
    #cam.release()
    cv2.destroyAllWindows()

connect_camera(0)
time.sleep(3)
cleanup()