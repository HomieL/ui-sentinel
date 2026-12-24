# Rerun on a second platform (macOS), after the M4 fixes

Run 2026-12-24 at commit 101d335 (branch m4-real-pages) with `ui-sentinel eval`, on macOS 26.5.1 (Apple M5 Pro), Playwright Chromium headless shell 161. The fixes in ADR 0002 were tuned on a Windows laptop; there, per the README and ADR 0002, the layered method scored 11/11 with 0 false findings on samples 011-019 and 12/12 with 0 on the synthetic samples.

On this machine recall is the same (23/23), but one clean sample (013, desktop) gets 34 pixel-region false findings. Most are text-line-sized regions inside the pricing cards, which fits content moved by a fractional amount that the fractional-shift rule (ADR 0002, 4b) does not explain on this platform. The cause has not been investigated yet. Samples 011-019 informed the fixes, so this is a development-set number on both platforms, not a generalization number. The held-out result is in [eval-v2-heldout-results.md](eval-v2-heldout-results.md).

Oracle intent (labels say which elements were meant to change). See evaluation.py for scoring rules.

| Method | Recall | False-positive findings (all PRs) | Clean PRs flagged |
|---|---|---|---|
| pixel_only | 5/23 (22%) | 390 | 4/8 |
| structural | 20/23 (87%) | 0 | 0/8 |
| layered | 23/23 (100%) | 34 | 1/8 |

Mean time per sample: 4.7s (max 5.4s; 3 viewports x 2 renders + diffs, one local machine, browser reused)

## Per sample

| Sample | Expected | pixel_only hits / FP | structural hits / FP | layered hits / FP |
|---|---|---|---|---|
| 001-buy-blue-price-truncated | 1 | 0 / 5 | 1 / 0 | 1 / 0 |
| 002-clean-buy-blue | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 003-shipping-badge-overlaps-title | 1 | 0 / 0 | 1 / 0 | 1 / 0 |
| 004-nav-links-overflow-mobile | 1 | 0 / 7 | 1 / 0 | 1 / 0 |
| 005-wishlist-icon-loses-name | 3 | 0 / 13 | 3 / 0 | 3 / 0 |
| 006-clean-promo-banner | 0 | 0 / 31 | 0 / 0 | 0 / 0 |
| 007-fixed-header-covers-content | 3 | 0 / 20 | 3 / 0 | 3 / 0 |
| 008-incomplete-buy-blue-desktop-only | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 009-clean-wishlist-text | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 010-description-size-image-lost | 3 | 3 / 2 | 0 / 0 | 3 / 0 |
| 011-pricing-cta-copy-truncated | 2 | 0 / 0 | 2 / 0 | 2 / 0 |
| 012-clean-pricing-cta-copy | 0 | 0 / 72 | 0 / 0 | 0 / 0 |
| 013-clean-pricing-popular-badge | 0 | 0 / 112 | 0 / 0 | 0 / 34 |
| 014-clean-checkout-cart-left | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 015-checkout-redeem-icon-loses-name | 3 | 0 / 0 | 3 / 0 | 3 / 0 |
| 016-checkout-labels-low-contrast | 3 | 0 / 6 | 3 / 0 | 3 / 0 |
| 017-product-nav-overflow-tablet | 1 | 0 / 1 | 1 / 0 | 1 / 0 |
| 018-clean-album-featured-card | 0 | 0 / 3 | 0 / 0 | 0 / 0 |
| 019-album-fixed-navbar-covers-hero | 2 | 2 / 118 | 2 / 0 | 2 / 0 |

## False positives (layered)

- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 294x3px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 119x38px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 153x88px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 252x2px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 96x16px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 254x3px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 294x5px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 247x36px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x55px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x29px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x29px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x32px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x29px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x32px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x3px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 936x3px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 87x44px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 76x16px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 92x16px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 53x16px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 69x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 66x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 37x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 112x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 110x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 68x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 94x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 123x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 51x17px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 142x16px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 98x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 43x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 88x14px changed region
- 013-clean-pricing-popular-badge [desktop] pixel/pixel_region : 63x14px changed region
