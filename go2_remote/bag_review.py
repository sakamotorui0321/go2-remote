"""Run a review tool in the same isolated ROS domain as the web bag player."""
import os
import sys
from .rosbag import replay_environment


def main():
    args = sys.argv[1:] or ['rviz2']
    os.execvpe(args[0], args, replay_environment())


if __name__ == '__main__':
    main()
