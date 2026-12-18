/* Client-side interactivity for Blissful Adobe */

document.addEventListener("DOMContentLoaded", () => {
  initMobileNav();
  initGalleryThumbs();
  initPaymentMethodToggle();
  initLiveAvailabilityCheck();
});

function initGalleryThumbs() {
  const mainImg = document.getElementById("hotel-gallery-main");
  const mainCaption = document.getElementById("hotel-gallery-caption");
  const thumbBtns = document.querySelectorAll(".gallery-thumb");
  if (!mainImg || !thumbBtns.length) return;

  thumbBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const src = btn.dataset.src;
      const caption = btn.dataset.caption || "";
      if (src) mainImg.src = src;
      if (mainCaption) mainCaption.textContent = caption;
      thumbBtns.forEach((el) => el.classList.remove("active"));
      btn.classList.add("active");
    });
  });
}

function initMobileNav() {
  const toggleBtn = document.getElementById("nav-toggle-btn");
  const navLinks = document.getElementById("primary-nav-links");
  if (!toggleBtn || !navLinks) return;

  toggleBtn.addEventListener("click", () => {
    const isOpen = navLinks.classList.toggle("open");
    toggleBtn.setAttribute("aria-expanded", String(isOpen));
  });
}

function initPaymentMethodToggle() {
  const selectEl = document.getElementById("payment_method");
  const cardFields = document.getElementById("card_fields");
  const upiFields = document.getElementById("upi_fields");
  const netbankingFields = document.getElementById("netbanking_fields");
  const hotelNote = document.getElementById("pay_at_hotel_note");

  if (!selectEl) return;

  const updateFields = () => {
    const val = selectEl.value;
    if (cardFields) {
      cardFields.classList.toggle("hidden", val !== "Credit Card" && val !== "Debit Card");
    }
    if (upiFields) {
      upiFields.classList.toggle("hidden", val !== "UPI");
    }
    if (netbankingFields) {
      netbankingFields.classList.toggle("hidden", val !== "Net Banking");
    }
    if (hotelNote) {
      hotelNote.classList.toggle("hidden", val !== "Pay at Hotel");
    }
  };

  selectEl.addEventListener("change", updateFields);
  updateFields();
}

function initLiveAvailabilityCheck() {
  const form = document.getElementById("booking-checkout-form");
  if (!form) return;

  const roomId = form.dataset.roomId;
  const checkInInput = document.getElementById("check_in");
  const checkOutInput = document.getElementById("check_out");
  const statusBanner = document.getElementById("live-availability-status");
  const submitBtn = document.getElementById("confirm-booking-btn");

  const nightsEl = document.getElementById("summary-nights");
  const subtotalEl = document.getElementById("summary-subtotal");
  const taxEl = document.getElementById("summary-tax");
  const totalEl = document.getElementById("summary-total");

  if (!roomId || !checkInInput || !checkOutInput) return;

  const formatINR = (amount) =>
    "₹" + Number(amount).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  const refreshQuote = async () => {
    const ci = checkInInput.value;
    const co = checkOutInput.value;
    if (!ci || !co) return;

    try {
      const resp = await fetch(
        `/api/availability?room_id=${encodeURIComponent(roomId)}&check_in=${encodeURIComponent(ci)}&check_out=${encodeURIComponent(co)}`
      );
      const data = await resp.json();

      if (data.available) {
        if (statusBanner) {
          statusBanner.className = "alert alert-success";
          statusBanner.textContent = `Room available for ${data.nights} night(s).`;
        }
        if (submitBtn) submitBtn.disabled = false;
        if (nightsEl) nightsEl.textContent = `${data.nights} night(s)`;
        if (subtotalEl) subtotalEl.textContent = formatINR(data.subtotal);
        if (taxEl) taxEl.textContent = formatINR(data.tax_amount);
        if (totalEl) totalEl.textContent = formatINR(data.total_amount);
      } else {
        if (statusBanner) {
          statusBanner.className = "alert alert-danger";
          statusBanner.textContent = data.reason || "Not available for selected dates.";
        }
        if (submitBtn) submitBtn.disabled = true;
      }
    } catch (_err) {
      // Server-side validation still enforces availability on POST
    }
  };

  checkInInput.addEventListener("change", refreshQuote);
  checkOutInput.addEventListener("change", refreshQuote);
}
