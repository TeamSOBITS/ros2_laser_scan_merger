"""The merger node against two made-up lidars."""
import math
import os
import signal
import subprocess
import time

import pytest
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan, PointCloud2
from sensor_msgs_py.point_cloud2 import read_points

T0 = 100.0
PERIOD = 0.1


@pytest.fixture
def lidars():
    process = subprocess.Popen([
        'ros2', 'run', 'ros2_laser_scan_merger', 'ros2_laser_scan_merger', '--ros-args',
        '-p', 'scanTopic1:=/one', '-p', 'scanTopic2:=/two', '-p', 'pointCloudTopic:=/merged',
        *[a for i in '12' for k in ('XOff', 'YOff', 'Alpha') for a in ('-p', f'laser{i}{k}:=0.0')]], start_new_session=True)
    rclpy.init()
    node = rclpy.create_node('fake_lidars')
    node.clouds = []
    node.create_subscription(PointCloud2, '/merged', node.clouds.append, qos_profile_sensor_data)
    pubs = {k: node.create_publisher(LaserScan, k, qos_profile_sensor_data) for k in ('/one', '/two')}

    def send(topic, stamp, ranges):
        msg = LaserScan(angle_min=0.0, angle_increment=0.1, angle_max=0.1 * (len(ranges) - 1), range_min=0.05, range_max=30.0, ranges=ranges)
        msg.header.stamp.sec, msg.header.stamp.nanosec = int(stamp), round((stamp % 1) * 1e9)
        pubs[topic].publish(msg)
        end = time.monotonic() + 0.03
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=0.01)

    node.send = send
    end = time.monotonic() + 10
    while not (all(p.get_subscription_count() for p in pubs.values()) and node.count_publishers('/merged')):
        assert time.monotonic() < end, 'the merger did not start'
        rclpy.spin_once(node, timeout_sec=0.05)
    yield node
    node.destroy_node()
    rclpy.shutdown()
    os.killpg(process.pid, signal.SIGINT)
    process.wait(10)


def distances(cloud):
    points = read_points(cloud, field_names=('x', 'y'))
    return [round(math.hypot(x, y), 3) for x, y in zip(points['x'].tolist(), points['y'].tolist()) if math.isfinite(x)]


def stamp(cloud):
    return cloud.header.stamp.sec + cloud.header.stamp.nanosec * 1e-9


def test_invalid_ranges_are_no_points(lidars):
    for i in range(3):
        lidars.send('/one', T0 + i * PERIOD, [2.0, -1.0, 0.0, 0.01, 65.533, math.inf, math.nan])
        lidars.send('/two', T0 + i * PERIOD, [3.0, -1.0])
    assert distances(lidars.clouds[-1]) == [2.0, 3.0]


@pytest.mark.parametrize('first', ['/one', '/two'])
@pytest.mark.parametrize('offset', [0.0, 0.03, 0.05, 0.08])
def test_pairs_scans_of_the_same_time(lidars, first, offset):
    """The distance tells which scan a point is from: 1 cm per period."""
    second = '/two' if first == '/one' else '/one'
    for i in range(12):
        lidars.send(first, T0 + i * PERIOD, [1.0 + 0.01 * i])
        lidars.send(second, T0 + i * PERIOD + offset, [2.0 + 0.01 * (i + offset / PERIOD)])
    clouds = lidars.clouds[1:]
    assert len(clouds) >= 9
    for cloud in clouds:
        one, two = sorted(distances(cloud))
        assert abs((two - 1.0) - one) <= 0.0061, 'scans too far apart in time'
        assert abs((one + two - 1.0) / 2 - (1.0 + 0.01 * (stamp(cloud) - T0) / PERIOD)) < 0.0011, 'wrong stamp'
    assert len({stamp(c) for c in clouds}) == len(clouds)


@pytest.mark.parametrize('lost', ['/one', '/two'])
def test_lost_scan_makes_no_wrong_pair(lidars, lost):
    for i in range(10):
        for topic, distance in (('/one', 1.0), ('/two', 2.0)):
            if i != 5 or topic != lost:
                lidars.send(topic, T0 + i * PERIOD, [distance + 0.01 * i])
    pairs = [sorted(distances(c)) for c in lidars.clouds[1:]]
    assert len(pairs) >= 7
    assert all(abs(two - one - 1.0) < 0.0011 for one, two in pairs), pairs
