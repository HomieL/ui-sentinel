# Phase-1 benchmark results

Oracle intent (labels say which elements were meant to change). See evaluation.py for scoring rules.

| Method | Recall | False-positive findings (all PRs) | Clean PRs flagged |
|---|---|---|---|
| pixel_only | 5/23 (22%) | 375 | 4/8 |
| structural | 19/23 (83%) | 14 | 2/8 |
| layered | 22/23 (96%) | 23 | 2/8 |

Mean time per sample: 5.0s (max 5.8s; 3 viewports x 2 renders + diffs, one local machine, browser reused)

## Per sample

| Sample | Expected | pixel_only hits / FP | structural hits / FP | layered hits / FP |
|---|---|---|---|---|
| 001-buy-blue-price-truncated | 1 | 0 / 3 | 1 / 0 | 1 / 0 |
| 002-clean-buy-blue | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 003-shipping-badge-overlaps-title | 1 | 0 / 0 | 1 / 0 | 1 / 0 |
| 004-nav-links-overflow-mobile | 1 | 0 / 7 | 1 / 0 | 1 / 1 |
| 005-wishlist-icon-loses-name | 3 | 0 / 12 | 3 / 0 | 3 / 0 |
| 006-clean-promo-banner | 0 | 0 / 31 | 0 / 0 | 0 / 0 |
| 007-fixed-header-covers-content | 3 | 0 / 18 | 3 / 0 | 3 / 0 |
| 008-incomplete-buy-blue-desktop-only | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 009-clean-wishlist-text | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 010-description-size-image-lost | 3 | 3 / 2 | 0 / 0 | 3 / 0 |
| 011-pricing-cta-copy-truncated | 2 | 0 / 0 | 2 / 0 | 2 / 0 |
| 012-clean-pricing-cta-copy | 0 | 0 / 72 | 0 / 4 | 0 / 4 |
| 013-clean-pricing-popular-badge | 0 | 0 / 108 | 0 / 4 | 0 / 5 |
| 014-clean-checkout-cart-left | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 015-checkout-redeem-icon-loses-name | 3 | 0 / 0 | 3 / 3 | 3 / 3 |
| 016-checkout-labels-low-contrast | 3 | 0 / 6 | 3 / 2 | 3 / 5 |
| 017-product-nav-overflow-tablet | 1 | 0 / 1 | 0 / 1 | 0 / 2 |
| 018-clean-album-featured-card | 0 | 0 / 3 | 0 / 0 | 0 / 0 |
| 019-album-fixed-navbar-covers-hero | 2 | 2 / 112 | 2 / 0 | 2 / 3 |

## False positives (layered)

- 004-nav-links-overflow-mobile [mobile] pixel/pixel_region : 308x844px changed region
- 012-clean-pricing-cta-copy [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(2): size: 320x352 -> 320x382
- 012-clean-pricing-cta-copy [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(3): size: 320x352 -> 320x382
- 012-clean-pricing-cta-copy [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(2): size: 256x342 -> 256x372
- 012-clean-pricing-cta-copy [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(3): size: 256x342 -> 256x372
- 013-clean-pricing-popular-badge [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(1): size: 320x352 -> 320x355
- 013-clean-pricing-popular-badge [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(3): size: 320x352 -> 320x355
- 013-clean-pricing-popular-badge [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(1): size: 256x342 -> 256x345
- 013-clean-pricing-popular-badge [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(3): size: 256x342 -> 256x345
- 013-clean-pricing-popular-badge [tablet] pixel/pixel_region : 230x5px changed region
- 015-checkout-redeem-icon-loses-name [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(2)>div:nth-of-type(1)>form:nth-of-type(1)>div:nth-of-type(1)>input:nth-of-type(1): size: 180x38 -> 221x38
- 015-checkout-redeem-icon-loses-name [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(2)>div:nth-of-type(1)>form:nth-of-type(1)>div:nth-of-type(1)>input:nth-of-type(1): size: 182x38 -> 223x38
- 015-checkout-redeem-icon-loses-name [mobile] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(2)>div:nth-of-type(1)>form:nth-of-type(1)>div:nth-of-type(1)>input:nth-of-type(1): size: 266x38 -> 307x38
- 016-checkout-labels-low-contrast [desktop] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(2)>div:nth-of-type(1): size: 328x1107 -> 328x1092
- 016-checkout-labels-low-contrast [desktop] pixel/pixel_region : 1440x15px changed region
- 016-checkout-labels-low-contrast [tablet] structure/resized body:nth-of-type(1)>div:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(2)>div:nth-of-type(1): size: 330x1103 -> 330x1089
- 016-checkout-labels-low-contrast [tablet] pixel/pixel_region : 780x14px changed region
- 016-checkout-labels-low-contrast [mobile] pixel/pixel_region : 402x24px changed region
- 017-product-nav-overflow-tablet [tablet] geometry/horizontal_overflow page: page is 844px wide in a 768px viewport; sticking out: #offcanvas>div:nth-of-type(2)>ul:nth-of-type(1)>li:nth-of-type(11)>a:nth-of-type(1), #offcanvas>div:nth-of-type(2)>ul:nth-of-type(1)>li:nth-of-type(12)>a:nth-of-type(1)>svg:nth-of-type(1), body:nth-of-type(1)>main:nth-of-type(1)>div:nth-of-type(1)>div:nth-of-type(2)
- 017-product-nav-overflow-tablet [tablet] pixel/pixel_region : 254x3253px changed region
- 019-album-fixed-navbar-covers-hero [desktop] pixel/pixel_region : 1440x150px changed region
- 019-album-fixed-navbar-covers-hero [tablet] pixel/pixel_region : 768x150px changed region
- 019-album-fixed-navbar-covers-hero [mobile] pixel/pixel_region : 390x90px changed region
