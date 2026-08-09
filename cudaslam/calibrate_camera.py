"""
calibrate_camera.py

One-time webcam calibration using a checkerboard pattern. Produces the
real camera intrinsics (K) and distortion coefficients your webcam
actually has, instead of the placeholder KITTI-dataset matrix used in
the skeleton's earlier version.

HOW TO USE:
  1. Print a checkerboard pattern (a standard 9x6 internal-corner board
     is assumed below - e.g. search "opencv checkerboard pattern pdf").
     Stick it to something flat and rigid (cardboard, clipboard).
  2. Run this script: python3 calibrate_camera.py
  3. Hold the checkerboard in front of your webcam at different angles,
     distances, and positions in the frame (corners, tilted, close,
     far). Press SPACE to capture a sample when the board is detected
     (it will be outlined in the preview). Aim for 15-20 good captures.
  4. Press 'q' when done. The script computes K and distortion
     coefficients and saves them to calibration.npz in this folder.
  5. Point the SLAM skeleton at that file (see CALIBRATION_FILE in
     gpu_slam_skeleton.py) so it uses your real camera's intrinsics.

If you don't have a printer, a checkerboard pattern displayed full-screen
on a second monitor or tablet also works reasonably well.
"""

import cv2
import numpy as np

# Number of INTERNAL corners on the checkerboard (not squares).
# A "9x6 checkerboard" commonly refers to a board with 10x7 squares,
# which has 9x6 internal corners - adjust to match your printed board.
BOARD_SIZE = (9, 6)
SQUARE_SIZE_MM = 25.0  # only affects scale of reprojection error reporting


def main(camera_index=0, output_path="calibration.npz"):
    # 3D points of the checkerboard corners in the board's own coordinate
    # system (Z=0 plane), scaled by real square size
    objp = np.zeros((BOARD_SIZE[0] * BOARD_SIZE[1], 3), np.float32)
    objp[:, :2] = np.mgrid[0:BOARD_SIZE[0], 0:BOARD_SIZE[1]].T.reshape(-1, 2)
    objp *= SQUARE_SIZE_MM

    obj_points = []  # 3D points, one array per captured sample
    img_points = []  # matching 2D corner locations, one array per sample

    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera index {camera_index}")

    print("Show the checkerboard to the camera. Press SPACE to capture "
          "when corners are detected (outlined in the preview). Press "
          "'q' when you have 15-20 good captures.")

    frame_size = None

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame_size = (frame.shape[1], frame.shape[0])

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        found, corners = cv2.findChessboardCorners(gray, BOARD_SIZE, None)

        display = frame.copy()
        if found:
            cv2.drawChessboardCorners(display, BOARD_SIZE, corners, found)

        cv2.putText(display, f"Captures: {len(obj_points)}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
        cv2.imshow("Calibration (SPACE=capture, q=finish)", display)

        key = cv2.waitKey(1) & 0xFF
        if key == ord(' ') and found:
            # refine corner locations to sub-pixel accuracy before storing
            criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
            refined = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)
            obj_points.append(objp)
            img_points.append(refined)
            print(f"Captured sample {len(obj_points)}")
        elif key == ord('q'):
            break

    cap.release()
    cv2.destroyAllWindows()

    if len(obj_points) < 8:
        print(f"Only {len(obj_points)} captures - calibration needs at least "
              f"8-10 for a reasonable result. Re-run and capture more.")
        return

    print(f"Calibrating with {len(obj_points)} samples...")
    rms_error, K, dist_coeffs, rvecs, tvecs = cv2.calibrateCamera(
        obj_points, img_points, frame_size, None, None
    )

    print(f"RMS reprojection error: {rms_error:.4f} (lower is better; "
          f"under ~0.5 is good, over ~1.0 suggests redoing the capture)")
    print("Camera matrix (K):")
    print(K)
    print("Distortion coefficients:")
    print(dist_coeffs.ravel())

    np.savez(output_path, K=K, dist_coeffs=dist_coeffs, rms_error=rms_error)
    print(f"Saved calibration to {output_path}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Checkerboard camera calibration")
    parser.add_argument("camera_index", nargs="?", type=int, default=0)
    parser.add_argument("--output", default="calibration.npz")
    args = parser.parse_args()
    main(camera_index=args.camera_index, output_path=args.output)