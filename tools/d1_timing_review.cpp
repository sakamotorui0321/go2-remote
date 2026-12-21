// Offline numerical reference for controller review. No device IO.
// An equal target produces NO duration. It must not be interpreted as
// an instruction to write zero milliseconds, keep torque, or power a motor.
#include <algorithm>
#include <array>
#include <cassert>
#include <cfenv>
#include <cmath>
#include <iostream>
#include <limits>
#include <optional>

namespace timing_review {
enum class Result { invalid, same_reading, timed };
struct Decision {
    Result result;
    std::optional<int> duration_ms;
};

// Reconstruct the nonzero timing calculation for the measured release,
// preserving the speed/acceleration caps and input units. Reject unknown
// intervals rather than silently manufacturing a positive denominator.
Decision evaluate(double measured, double target, int interval_ms) {
    const Decision invalid{Result::invalid, std::nullopt};
    if (!std::isfinite(measured) || !std::isfinite(target) ||
        std::abs(measured) > 180 || std::abs(target) > 180 ||
        interval_ms <= 0 || interval_ms > 65535)
        return invalid;
    const double distance = std::abs(target-measured);
    if (distance == 0)
        return {Result::same_reading, std::nullopt};
    const double rate = 1000. / interval_ms;
    const double speed = std::min(distance * rate, 114.59156);
    const double acceleration = std::min(speed * rate, 71.619725);
    // Rationalized to avoid cancellation when the displacement is small.
    const double denom = std::sqrt(speed*speed + 2*distance*acceleration) + speed;
    if (!(denom > 0) || !std::isfinite(denom))
        return invalid;
    const double ms = 3600*distance / denom;
    if (!std::isfinite(ms) || ms < 1 || ms > 65535)
        return invalid;
    return {Result::timed, static_cast<int>(ms)};
}
}

int main() {
    using namespace timing_review;
    std::feclearexcept(FE_ALL_EXCEPT);
    int equal = 0, nonzero = 0;
    for (int interval : {1, 40, 100, 525, 650}) {
        for (int i = -1800; i <= 1800; ++i) {
            const double position = i / 10.;
            auto same = evaluate(position, position, interval);
            assert(same.result == Result::same_reading && !same.duration_ms);
            ++equal;
            if (!i) continue;
            auto t = evaluate(0., position, interval);
            auto reverse = evaluate(position, 0., interval);
            assert(t.result == Result::timed && t.duration_ms == reverse.duration_ms);
            const double d = std::abs(position);
            const double v = std::min(114.59156, d / interval * 1000);
            const double a = std::min(71.619725, v / interval * 1000);
            const double ref = (std::sqrt(v*v + 2*d*a)-v) * 1800 / a;
            assert(std::abs(*t.duration_ms-ref) <= 1.);
            ++nonzero;
        }
    }
    for (int delay : {-1, 0, 65536})
        assert(evaluate(0, 0, delay).result == Result::invalid);
    for (double bad : {std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity(), -181.}) {
        assert(!evaluate(bad, 0, 40).duration_ms);
        assert(!evaluate(0, bad, 40).duration_ms);
    }
    assert(!std::fetestexcept(FE_DIVBYZERO | FE_INVALID | FE_OVERFLOW));
    std::cout << "equal=" << equal << " nonzero=" << nonzero << " OK\n";
}
